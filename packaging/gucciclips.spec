# PyInstaller spec for the GucciClips desktop app.
#   pyinstaller packaging/gucciclips.spec --noconfirm
# Output: dist/GucciClips/ (Windows/Linux) or dist/GucciClips.app (macOS)
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent
PKG = Path(SPECPATH)

datas = [
    (str(ROOT / "static"), "static"),
    (str(ROOT / "app" / "assets"), "app/assets"),
]
binaries = []
hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("yt_dlp")
    + ["app.main", "app.desktop", "multipart", "python_multipart"]
)

# Packages with data files / native libraries PyInstaller won't find alone.
for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "yt_dlp_ejs", "webview", "av", "cv2"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:  # optional on some platforms
        print(f"note: could not collect {pkg}: {exc}")

# Bundled ffmpeg / ffprobe / deno from packaging/fetch_binaries.py
bin_dir = PKG / "bin"
if bin_dir.is_dir():
    for f in bin_dir.iterdir():
        binaries.append((str(f), "bin"))
else:
    print("WARNING: packaging/bin missing; the app will need ffmpeg installed on the computer")

a = Analysis(
    [str(PKG / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pytest", "IPython", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)

icon = str(PKG / ("icon.icns" if sys.platform == "darwin" else "icon.ico"))
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="GucciClips",
    console=False,
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="GucciClips", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="GucciClips.app",
        icon=icon,
        bundle_identifier="app.gucciclips.desktop",
        info_plist={
            "CFBundleDisplayName": "GucciClips",
            "CFBundleShortVersionString": "1.0.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
