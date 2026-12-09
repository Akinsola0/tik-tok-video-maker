@echo off
rem GucciClips launcher for Windows (run from source).
rem Prefer GucciClips-Windows-Setup.exe from the GitHub Releases page.
cd /d "%~dp0"
where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo ffmpeg is required. Install it with:  winget install Gyan.FFmpeg
  echo then close and reopen this window.
  pause
  exit /b 1
)
if not exist .venv (
  echo First run: setting up GucciClips, this takes a minute...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -q --upgrade pip
  .venv\Scripts\python -m pip install -q -r requirements.txt
)
.venv\Scripts\python -m pip install -q --upgrade "yt-dlp[default]"
.venv\Scripts\python -m app %*
