"""Smart framing: find where the main subject is over time.

For each sampled frame (5 per second, at low resolution) we build a
left-to-right "interest" profile from three signals:

  * faces       (YuNet face detector, strongest signal)
  * movement    (what changed since the previous frame: talking, gestures)
  * saliency    (what stands out visually: works on cartoons too)

plus a gentle pull to the centre. A 9:16 window slides across that profile
and the position covering the most interest wins. Positions are then
smoothed per scene into calm, camera-like moves (a dead zone so it doesn't
twitch, an eased pan when the subject really moves), and the camera cuts
instantly at scene changes instead of panning across them.

Results are subject centres as fractions of the frame width, independent
of zoom, so the same analysis serves every zoom level and layout.
"""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

import numpy as np

from . import paths

SAMPLE_FPS = 5
SMALL_W = 320
_detector = None
_detector_lock = threading.Lock()
_cache: dict[tuple, dict] = {}


def _faces(frame_bgr: np.ndarray) -> list[tuple[float, float, float]]:
    """Return (center_x_px, width_px, score) for each face."""
    global _detector
    try:
        import cv2
    except ImportError:
        return []
    h, w = frame_bgr.shape[:2]
    with _detector_lock:
        if _detector is None:
            model = paths.RESOURCES / "app" / "assets" / "models" / "yunet.onnx"
            _detector = cv2.FaceDetectorYN.create(str(model), "", (w, h), 0.6, 0.3, 50)
        _detector.setInputSize((w, h))
        _, found = _detector.detect(frame_bgr)
    if found is None:
        return []
    return [(float(f[0] + f[2] / 2), float(f[2]), float(f[14])) for f in found]


def _saliency(gray: np.ndarray) -> np.ndarray:
    """Spectral-residual saliency (Hou & Zhang 2007), column profile."""
    h, w = gray.shape
    sw = 64
    sh = max(8, round(h * sw / w))
    small = _resize(gray, sw, sh)
    f = np.fft.fft2(small)
    log_amp = np.log(np.abs(f) + 1e-8)
    phase = np.angle(f)
    k = np.ones((3, 3)) / 9
    avg = _conv2(log_amp, k)
    sal = np.abs(np.fft.ifft2(np.exp(log_amp - avg + 1j * phase))) ** 2
    sal = _conv2(sal, np.ones((5, 5)) / 25)
    col = sal.sum(axis=0)
    return np.interp(np.linspace(0, sw - 1, w), np.arange(sw), col)


def _resize(img: np.ndarray, w: int, h: int) -> np.ndarray:
    ys = (np.arange(h) * img.shape[0] / h).astype(int)
    xs = (np.arange(w) * img.shape[1] / w).astype(int)
    return img[ys][:, xs].astype(np.float64)


def _conv2(a: np.ndarray, k: np.ndarray) -> np.ndarray:
    ph, pw = k.shape[0] // 2, k.shape[1] // 2
    p = np.pad(a, ((ph, ph), (pw, pw)), mode="edge")
    out = np.zeros_like(a)
    for i in range(k.shape[0]):
        for j in range(k.shape[1]):
            out += k[i, j] * p[i:i + a.shape[0], j:j + a.shape[1]]
    return out


def _norm(v: np.ndarray) -> np.ndarray:
    v = np.clip(v - np.median(v), 0, None)
    s = v.sum()
    return v / s if s > 0 else v


def _gauss(x: np.ndarray, mu: float, sigma: float) -> np.ndarray:
    return np.exp(-0.5 * ((x - mu) / max(sigma, 1e-6)) ** 2)


def _smooth(v: np.ndarray, sigma: float) -> np.ndarray:
    if len(v) < 3 or sigma <= 0:
        return v
    r = int(3 * sigma) + 1
    k = _gauss(np.arange(-r, r + 1), 0, sigma)
    k /= k.sum()
    return np.convolve(np.pad(v, r, mode="edge"), k, mode="valid")


def _camera(targets: np.ndarray, deadzone: float = 0.04, ease: float = 0.45) -> np.ndarray:
    """Calm camera: ignore small wobbles, ease towards real moves."""
    cam = np.empty_like(targets)
    c = targets[0]
    for i, t in enumerate(targets):
        d = t - c
        if abs(d) > deadzone:
            c += (d - np.sign(d) * deadzone) * ease
        cam[i] = c
    return cam


def analyze(source: Path, start: float, duration: float, src_w: int, src_h: int,
            on_status=None, cancel: threading.Event | None = None) -> dict:
    """Return {"times", "centers", "cuts", "faces_found"}; times relative to clip start."""
    key = (str(source), round(start, 2), round(duration, 2))
    if key in _cache:
        return _cache[key]

    sw = SMALL_W
    sh = max(2, round(sw * src_h / src_w / 2) * 2)
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
           "-i", str(source), "-an", "-vf", f"fps={SAMPLE_FPS},scale={sw}:{sh}:flags=area",
           "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kw)
    frame_bytes = sw * sh * 3
    total = max(1, int(duration * SAMPLE_FPS))

    # The narrowest window we might use: a full-height 9:16 crop.
    win = max(4, int(round(sw * min(1.0, (9 / 16) / (src_w / src_h)))))
    xs = np.arange(sw, dtype=np.float64)
    center_prior = _gauss(xs, sw / 2, sw * 0.35)
    center_prior /= center_prior.sum()

    centers, hists, faces_found = [], [], 0
    prev = None
    i = 0
    try:
        while True:
            if cancel and cancel.is_set():
                raise InterruptedError
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            bgr = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            gray = bgr.mean(axis=2)

            face_col = np.zeros(sw)
            for cx, fw, score in _faces(np.ascontiguousarray(bgr)):
                face_col += score * fw * _gauss(xs, cx, max(fw * 0.6, 3))
                faces_found += 1
            motion_col = np.zeros(sw) if prev is None else np.abs(gray - prev).sum(axis=0)
            sal_col = _saliency(gray)

            profile = (3.0 * _norm(face_col) + 1.3 * _norm(motion_col)
                       + 1.0 * _norm(sal_col) + 0.35 * center_prior)
            # Best window position = most interest inside a 9:16 window.
            score = np.convolve(profile, np.ones(win), mode="valid")
            best_left = int(np.argmax(score))
            centers.append((best_left + win / 2) / sw)

            h, _ = np.histogram(gray, bins=32, range=(0, 256))
            hists.append(h / h.sum())
            prev = gray
            i += 1
            if on_status and i % 5 == 0:
                on_status(min(i / total, 1.0), f"Finding the main subject… {min(i / total, 1) * 100:.0f}%")
    finally:
        proc.kill()
        proc.wait()

    if not centers:
        result = {"times": [0.0], "centers": [0.5], "cuts": [], "faces_found": 0}
        _cache[key] = result
        return result

    times = np.arange(len(centers)) / SAMPLE_FPS
    raw = np.array(centers)

    # Scene cuts: big jumps in the brightness histogram.
    cuts = [0]
    for k in range(1, len(hists)):
        if np.abs(hists[k] - hists[k - 1]).sum() > 0.6:
            cuts.append(k)
    cuts.append(len(raw))

    # The first frame of each scene has no usable movement signal (nothing
    # before it, or the cut itself looks like "everything moved").
    for a, b in zip(cuts, cuts[1:]):
        if b - a > 1:
            raw[a] = raw[a + 1]

    smooth = np.empty_like(raw)
    for a, b in zip(cuts, cuts[1:]):
        seg = raw[a:b]
        seg = np.array([np.median(seg[max(0, j - 2):j + 3]) for j in range(len(seg))])  # drop one-off blips
        seg = _smooth(seg, 1.5)
        # Run the camera forwards and backwards and average: because the whole
        # clip is known in advance this anticipates moves instead of lagging.
        seg = (_camera(seg) + _camera(seg[::-1])[::-1]) / 2
        smooth[a:b] = _smooth(seg, 1.0)

    result = {
        "times": [round(float(t), 3) for t in times],
        "centers": [round(float(c), 4) for c in np.clip(smooth, 0, 1)],
        "cuts": [round(float(times[c]), 3) for c in cuts[1:-1]],
        "faces_found": faces_found,
    }
    _cache[key] = result
    return result


def center_at(track: dict, t: float) -> float:
    """Subject centre at clip time t (no panning across scene cuts)."""
    times, centers, cuts = track["times"], track["centers"], track.get("cuts", [])
    # Only interpolate between samples in the same scene.
    seg_start = max([c for c in cuts if c <= t], default=0.0)
    later = [c for c in cuts if c > t]
    seg_end = later[0] if later else float("inf")
    pts = [(tt, cc) for tt, cc in zip(times, centers) if seg_start <= tt < seg_end]
    if not pts:
        return centers[0]
    ts, cs = zip(*pts)
    return float(np.interp(t, ts, cs))


def sendcmd_script(track: dict, duration: float, fps: float, scaled_w: int, crop_w: int,
                   target: str = "crop@follow") -> str:
    """ffmpeg sendcmd lines that move the crop window every frame."""
    if scaled_w <= crop_w:
        return ""
    r = crop_w / scaled_w
    lines = []
    n = int(duration * fps) + 1
    last = None
    for k in range(n):
        t = k / fps
        c = center_at(track, t)
        left = min(max(c - r / 2, 0.0), 1 - r)
        x = int(round(left * scaled_w / 2) * 2)
        x = min(max(x, 0), scaled_w - crop_w)
        if x != last:
            lines.append(f"{t:.3f} {target} x {x};")
            last = x
    return "\n".join(lines) + "\n"
