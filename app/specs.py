"""Platform delivery specs for GucciClips.

Researched December 2026. Both platforms publish conflicting numbers across
help pages and third-party guides, so we use the conservative values and
surface warnings rather than hard-failing where a limit is fuzzy.

TikTok
  * 9:16 vertical, 1080x1920 recommended (720x1280 minimum).
  * Upload length up to 60 min (10 min via in-app camera / posting API).
  * File size: ~287 MB iOS app, ~72 MB Android app, much larger on web.
  * MP4/MOV, H.264, 24-60 fps.
  * TikTok accepts 4K uploads but re-encodes for playback.

Instagram Reels
  * Aspect between 1.91:1 and 9:16, 9:16 at 1080x1920 recommended.
  * Minimum 30 fps and 720 px (Instagram help center).
  * Up to 3 min is the "recommended to new audiences" window; longer Reels
    are allowed but not pushed to non-followers.
  * 4 GB max file size; MP4/MOV, H.264 + AAC.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Quality:
    key: str
    label: str
    width: int
    height: int
    crf: int
    maxrate: str
    bufsize: str


QUALITIES = {
    "4k": Quality("4k", "4K UHD (2160x3840)", 2160, 3840, 17, "45M", "90M"),
    "1080p": Quality("1080p", "Full HD (1080x1920)", 1080, 1920, 18, "15M", "30M"),
}


@dataclass(frozen=True)
class Platform:
    key: str
    label: str
    max_seconds: int          # hard-ish limit for upload
    recommended_seconds: int  # beyond this we warn
    min_fps: int
    max_fps: int
    size_warnings: tuple = field(default_factory=tuple)  # (bytes, message)


MB = 1024 * 1024

PLATFORMS = {
    "tiktok": Platform(
        key="tiktok",
        label="TikTok",
        max_seconds=60 * 60,
        recommended_seconds=10 * 60,
        min_fps=24,
        max_fps=60,
        size_warnings=(
            (72 * MB, "Over 72 MB: the TikTok Android app may refuse it. Upload from tiktok.com on desktop instead."),
            (287 * MB, "Over 287 MB: the TikTok iOS app may refuse it. Upload from tiktok.com on desktop instead."),
        ),
    ),
    "instagram": Platform(
        key="instagram",
        label="Instagram Reels",
        max_seconds=20 * 60,
        recommended_seconds=3 * 60,
        min_fps=30,
        max_fps=60,
        size_warnings=(
            (4 * 1024 * MB, "Over 4 GB: Instagram will reject this file. Shorten the clip or use 1080p."),
        ),
    ),
}

FRAMINGS = {
    "smart": "Smart follow: crop follows the main subject",
    "split": "Split screen: whole shot on top, close-up below",
    "blur": "Fit with blurred background",
    "crop": "Crop to fill (choose position)",
    "bars": "Fit with black bars",
}
