<p align="center"><img src="packaging/icon-256.png" width="96" alt="GucciClips icon"></p>
<h1 align="center">GucciClips</h1>
<p align="center"><b>Your best moments, made vertical.</b><br>
A desktop app that turns your YouTube videos into 4K vertical clips with auto-captions for TikTok and Instagram Reels.</p>

![GucciClips screenshot](docs/screenshot.png)

## What it does

1. **Source:** open a video from your computer, or paste a YouTube link. Links download the best available quality, up to 4K.
2. **Trim:** type a start and end time (`95`, `1:35` or `00:01:35.500`), or press **Set from player** while you watch. Badges show whether the length suits each platform.
3. **Auto-captions:** speech-to-text runs on your own computer: free, private, and no account needed. Choose a style:
   - **Pop:** 2–3 words at a time, with the spoken word lit up in pink, yellow, green or white
   - **Punch:** one big word at a time
   - **Clean:** a full line on a soft dark box

   Then fix any misheard word in the caption editor, and pick the position (lower third, center or top) and language (auto-detected by default). Captions are burned into the video, kept clear of the TikTok and Reels buttons, and also saved as an `.srt` file.
4. **Format:** TikTok, Instagram Reels or both; 4K (2160×3840) or 1080p; and how to fit a wide video into 9:16:
   - **✨ Smart follow** (default): the crop follows the main character automatically, using faces, movement and what stands out visually. It pans smoothly like a camera operator and cuts cleanly at scene changes. The **Zoom** slider trades "fill the screen" for "show more of the scene", with a blurred background filling the spare space.
   - **Split screen:** the whole shot on top, with a close-up that follows the character below.
   - **Fit + blurred background**, **Crop to fill** (fixed position) or **Fit + black bars**.

   A live phone preview shows the framing, including the tracked crop, and the captions before you render.
5. **Done:** the desktop app saves clips to `Videos/GucciClips` (on a Mac, `Movies/GucciClips`) and has a **Show in folder** button.

## Install the desktop app

The installers are built automatically by GitHub Actions; see [Building the installers](#building-the-installers).

| Computer | File | Notes |
|---|---|---|
| Windows 10/11 | `GucciClips-Windows-Setup.exe` | Windows may say "Windows protected your PC". Click **More info → Run anyway**, because the app isn't code-signed. |
| Mac with Apple chip (M1–M4) | `GucciClips-macOS-AppleSilicon.dmg` | Drag it to Applications. The first time, **right-click the app → Open** (it isn't notarised by Apple). |
| Intel Mac | `GucciClips-macOS-Intel.dmg` | Same as above. |

ffmpeg and everything else are bundled, so there's nothing else to install. The first time you make captions, GucciClips downloads the speech model once: Fast ~145 MB, Balanced ~480 MB, Most accurate ~1.5 GB. After that it works offline.

### Building the installers

1. On GitHub, open the repository's **Actions** tab, choose **Build desktop app**, then **Run workflow**. After about 15 minutes the installers appear under the run's **Artifacts**.
2. To publish a proper download page, push a version tag; a GitHub Release with all installers is created automatically:

```bash
git tag v1.0.0
```

```bash
git push origin v1.0.0
```

The build fails on purpose if the bundled ffmpeg can't burn captions or encode H.264, so a broken installer never ships.

## Run from source (developers)

Needs Python 3.10+ and ffmpeg (`brew install ffmpeg`, `winget install Gyan.FFmpeg`, or `sudo apt install ffmpeg`).

```bash
./run.sh
```

On Windows run `run.bat` instead. Either way the first run sets up a virtual environment and then opens the GucciClips window. Add `--browser` to use your normal web browser instead.

Tests:

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest
```

Layout: `app/specs.py` (platform rules), `app/captions.py` (Whisper transcription, caption styles, ASS/SRT), `app/processing.py` (yt-dlp, ffprobe, ffmpeg, jobs), `app/main.py` (local HTTP API), `app/desktop.py` (native window), `static/` (UI), `packaging/` (installers).

## Platform specs (researched Dec 2026)

| | TikTok | Instagram Reels |
|---|---|---|
| Aspect / size | 9:16, 1080×1920 recommended (4K accepted) | 9:16, 1080×1920 recommended |
| Length | up to 60 min upload (10 min in-app camera / API) | up to 3 min to reach non-followers (longer allowed) |
| File size | ~72 MB Android app, ~287 MB iOS app; larger via tiktok.com | 4 GB |
| Frame rate | 24–60 fps | 30 fps minimum |
| Format | MP4/MOV, H.264 | MP4/MOV, H.264 + AAC |

**GucciClips output:** H.264 High profile, CRF 17 (4K) / 18 (1080p), yuv420p, BT.709, AAC 192 kbps 48 kHz stereo, source frame rate kept (clamped to 30–60 fps), 2-second keyframes, fast-start MP4. Limits live in `app/specs.py`.

### About 4K

- The output really is 2160×3840. If the source is 1080p it has to be **upscaled**, and the app warns you. Cropping 16:9 to fill 9:16 enlarges the picture ~3.6×, so even a 4K source is upscaled when cropped.
- TikTok and Instagram re-encode every upload and usually play at 1080p. A high-quality 4K master still gives their encoder the best starting point.
- 4K files are big. Upload them from a computer browser rather than the phone app.

## Good to know

- Only repurpose YouTube videos **you own** or have permission to use.
- YouTube changes often. If links stop working, install the newest GucciClips release; it bundles the latest downloader.
- Speech-to-text can mishear names and slang, so check the caption editor before rendering.
- Rendering 4K is CPU-heavy, and GucciClips renders one clip at a time. Pick **Fast** for drafts.

## Credits & licences

Caption fonts are bundled under the SIL Open Font License (`app/assets/fonts/LICENSE-OFL.txt`): Montserrat (© The Montserrat Project Authors), Anton (© The Anton Project Authors) and Poppins (© The Poppins Project Authors). Speech recognition uses OpenAI Whisper models via faster-whisper (MIT). Face detection for Smart follow uses the YuNet model (MIT, © Shiqi Yu; `app/assets/models/LICENSE-YuNet.txt`) via OpenCV. Video processing uses FFmpeg. Brand guidelines are in [BRAND.md](BRAND.md).
