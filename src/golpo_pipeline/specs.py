"""Technical specs and Shorts/Reels safe-zone model (1080x1920 canvas)."""
from __future__ import annotations

from dataclasses import dataclass, asdict

WIDTH = 1080
HEIGHT = 1920
FPS = 30
VIDEO_CODEC = "libx264"
PIX_FMT = "yuv420p"
AUDIO_CODEC = "aac"
AUDIO_SAMPLE_RATE = 48000
AUDIO_BITRATE = "192k"
TARGET_LUFS = -14.0
TARGET_TRUE_PEAK = -1.5

SUPPORTED_LANGS = ("bn", "en")
FRAMING_MODES = ("cover", "contain_blur", "letterbox")
MOTION_PRESETS = ("static", "zoom_in", "zoom_out", "pan_left", "pan_right")
TRANSITIONS = ("cut", "crossfade")


@dataclass(frozen=True)
class SafeZone:
    """Margins (in pixels on a 1080x1920 canvas) covered by platform UI.

    Values are conservative unions of YouTube Shorts, Facebook Reels and
    Instagram Reels overlays: top status/search bar, bottom caption/handle/
    audio strip, right-hand action buttons (like/comment/share).
    """

    top: int = 220
    bottom: int = 420
    right: int = 180
    left: int = 60

    @property
    def content_box(self) -> tuple[int, int, int, int]:
        """(x0, y0, x1, y1) of the safe content area."""
        return (self.left, self.top, WIDTH - self.right, HEIGHT - self.bottom)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["content_box"] = list(self.content_box)
        return d


DEFAULT_SAFE_ZONE = SafeZone()
