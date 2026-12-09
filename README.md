<p align="center"><img src="static/logo.svg" width="88" alt="ClipShift logo"></p>
<h1 align="center">ClipShift</h1>
<p align="center"><b>Long-form in. Vertical-ready out.</b><br>
Turn your YouTube videos into 4K vertical clips for TikTok and Instagram Reels.</p>

![ClipShift screenshot](docs/screenshot.png)

## What it does

1. **Source:** upload a video from your computer, or paste a YouTube link (`youtube.com/watch`, `youtu.be`, `/shorts/`). Links download the best available quality up to 4K.
2. **Trim:** type a start and end time (`95`, `1:35` or `00:01:35.500`), or press **Set from player** while you scrub. **Preview clip** plays only that range. Badges show whether the length fits each platform.
3. **Format:** choose TikTok, Instagram Reels or both; **4K (2160×3840)** or **1080p (1080×1920)**; and how to fit a 16:9 video into 9:16:
   - **Fit + blurred background:** the whole frame, with a blurred fill behind it
   - **Crop to fill:** full screen, with a slider for which part to keep
   - **Fit + black bars:** classic letterbox

   A live phone-shaped preview shows the result before you render.
4. **Download** one MP4 per platform, with warnings if a file is too big for a phone app or a clip is too long.

Everything runs on your own machine. Nothing is uploaded anywhere except to the local ClipShift server.

## Install & run

You need **Python 3.10+** and **ffmpeg**. Node.js is recommended for YouTube links, because yt-dlp uses it to unlock all formats.

| OS | Install ffmpeg (+ Node) | Start ClipShift |
|---|---|---|
| macOS | `brew install ffmpeg node` | `./run.sh` |
| Windows | `winget install Gyan.FFmpeg OpenJS.NodeJS` | double-click `run.bat` |
| Linux | `sudo apt install ffmpeg nodejs` | `./run.sh` |

The first run creates a virtual environment and installs dependencies. Your browser then opens at **http://localhost:8765**. Every launch updates `yt-dlp`, because YouTube changes often.

**Docker:**

```bash
docker build -t clipshift .
```

```bash
docker run -p 8765:8765 -v clipshift-data:/app/workspace clipshift
```

## Platform specs (researched Dec 2026)

| | TikTok | Instagram Reels |
|---|---|---|
| Aspect / size | 9:16, 1080×1920 recommended (4K accepted) | 9:16, 1080×1920 recommended |
| Length | up to 60 min upload (10 min in-app camera / API) | up to 3 min to reach non-followers (longer allowed) |
| File size | ~72 MB Android app, ~287 MB iOS app; larger via tiktok.com | 4 GB |
| Frame rate | 24–60 fps | 30 fps minimum |
| Format | MP4/MOV, H.264 | MP4/MOV, H.264 + AAC |

**ClipShift output:** H.264 High profile, CRF 17 (4K) / 18 (1080p) with a bitrate cap, yuv420p, BT.709 colour, AAC 192 kbps 48 kHz stereo, source frame rate kept (clamped to 30–60 fps), 2-second keyframes, fast-start MP4. Both platforms use the same specs, so each clip is encoded once and saved under a name for each platform.

Platforms change these limits often. They live in one file, `app/specs.py`.

### About 4K

- The output really is 2160×3840. But if the source is 1080p, ClipShift has to **upscale** it, and the app warns you when that happens. For true 4K detail, start from a 4K source. A centre-crop from 16:9 needs a source about 3.6× taller than the output, so even a 4K landscape source gets upscaled when cropped.
- TikTok and Instagram re-encode every upload, and playback usually tops out at 1080p. Uploading a high-quality 4K master still gives their encoder the best starting point.
- 4K files are big. Upload them from a desktop browser rather than the phone app.

## Notes

- Only download and repurpose YouTube videos **you own** or have permission to use. Downloading other people's videos can break YouTube's Terms of Service and copyright law.
- Rendering 4K is CPU-heavy, so ClipShift renders one clip at a time. Pick **Fast** for drafts.
- Files are kept in `workspace/` and cleaned up after 24 hours. A YouTube video is downloaded once and reused, so cutting several clips from it is fast.

## Development

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest
```

Layout: `app/specs.py` (platform rules), `app/processing.py` (yt-dlp, ffprobe, ffmpeg, jobs), `app/main.py` (HTTP API, docs at `/api/docs`), `static/` (UI). Brand guidelines are in [BRAND.md](BRAND.md).
