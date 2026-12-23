"""Vertical 9:16 framing, Ken Burns motion presets and safe-zone guides."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .specs import DEFAULT_SAFE_ZONE, FPS, FRAMING_MODES, HEIGHT, MOTION_PRESETS, WIDTH, SafeZone

SUPERSAMPLE = 2  # scenes are composed at 2x then resolved by zoompan (reduces Ken Burns jitter)


def _even(n: float) -> int:
    return int(round(n / 2.0)) * 2


@dataclass
class FramingSpec:
    mode: str = "cover"
    focal_x: float = 0.5
    focal_y: float = 0.5
    background_blur: float = 24.0
    background_dim: float = -0.08

    def validate(self) -> None:
        if self.mode not in FRAMING_MODES:
            raise ValueError(f"Unknown framing mode '{self.mode}'. Choose from {FRAMING_MODES}")
        for name, v in (("focal_x", self.focal_x), ("focal_y", self.focal_y)):
            if not 0.0 <= float(v) <= 1.0:
                raise ValueError(f"{name} must be within 0..1, got {v}")


def cover_crop_box(src_w: int, src_h: int, focal_x: float = 0.5, focal_y: float = 0.5,
                   target_w: int = WIDTH, target_h: int = HEIGHT) -> tuple[int, int, int, int]:
    """Return (crop_w, crop_h, crop_x, crop_y) in source pixels for a focal-point cover crop."""
    target_ar = target_w / target_h
    src_ar = src_w / src_h
    if src_ar > target_ar:  # too wide -> crop horizontally
        crop_h = src_h
        crop_w = int(round(src_h * target_ar))
    else:  # too tall -> crop vertically
        crop_w = src_w
        crop_h = int(round(src_w / target_ar))
    crop_w = min(crop_w, src_w)
    crop_h = min(crop_h, src_h)
    x = int(round((src_w - crop_w) * focal_x))
    y = int(round((src_h - crop_h) * focal_y))
    x = max(0, min(x, src_w - crop_w))
    y = max(0, min(y, src_h - crop_h))
    return crop_w, crop_h, x, y


def framing_filtergraph(src_label: str, out_label: str, spec: FramingSpec, scale: int = SUPERSAMPLE,
                        fps: int = FPS) -> str:
    """Build a filtergraph chunk that turns [src_label] into a framed 9:16 stream [out_label].

    Output size is (WIDTH*scale) x (HEIGHT*scale) so motion can be applied with headroom.
    """
    spec.validate()
    w, h = _even(WIDTH * scale), _even(HEIGHT * scale)
    fx, fy = float(spec.focal_x), float(spec.focal_y)
    pre = f"[{src_label}]fps={fps},setsar=1"
    if spec.mode == "cover":
        g = (f"{pre},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
             f"crop={w}:{h}:'(iw-{w})*{fx:.4f}':'(ih-{h})*{fy:.4f}',setsar=1[{out_label}]")
    elif spec.mode == "letterbox":
        g = (f"{pre},scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
             f"pad={w}:{h}:'(ow-iw)*{fx:.4f}':'(oh-ih)*{fy:.4f}':color=black,setsar=1[{out_label}]")
    else:  # contain_blur
        blur = max(1.0, spec.background_blur * scale)
        g = (f"{pre},split=2[{src_label}_bg][{src_label}_fg];"
             f"[{src_label}_bg]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
             f"crop={w}:{h},boxblur=luma_radius={blur:.1f}:luma_power=2:chroma_radius={blur / 2:.1f}:chroma_power=2,"
             f"eq=brightness={spec.background_dim:.3f}[{src_label}_bgb];"
             f"[{src_label}_fg]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[{src_label}_fgs];"
             f"[{src_label}_bgb][{src_label}_fgs]overlay=(W-w)*{fx:.4f}:(H-h)/2:shortest=1,setsar=1[{out_label}]")
    return g


@dataclass
class MotionSpec:
    preset: str = "static"
    amount: float = 0.15
    focal_x: float = 0.5
    focal_y: float = 0.5

    def validate(self) -> None:
        if self.preset not in MOTION_PRESETS:
            raise ValueError(f"Unknown motion preset '{self.preset}'. Choose from {MOTION_PRESETS}")
        if not 0.0 <= float(self.amount) <= 1.0:
            raise ValueError(f"motion amount must be within 0..1, got {self.amount}")


def _ease(p: str) -> str:
    """Smoothstep easing of progress expression p (0..1)."""
    return f"(({p})*({p})*(3-2*({p})))"


def ken_burns_filter(frames: int, motion: MotionSpec, fps: int = FPS,
                     out_w: int = WIDTH, out_h: int = HEIGHT) -> str:
    """zoompan filter producing exactly ``frames`` output frames at out_w x out_h.

    The input is expected to be the supersampled framed scene.
    """
    motion.validate()
    n = max(1, int(frames))
    p = "0" if n <= 1 else f"min(on/{n - 1},1)"
    e = _ease(p)
    a = float(motion.amount)
    cx = f"(iw-iw/zoom)*{float(motion.focal_x):.4f}"
    cy = f"(ih-ih/zoom)*{float(motion.focal_y):.4f}"
    if motion.preset == "static":
        z, x, y = "1", cx, cy
    elif motion.preset == "zoom_in":
        z, x, y = f"1+{a:.4f}*{e}", cx, cy
    elif motion.preset == "zoom_out":
        z, x, y = f"{1 + a:.4f}-{a:.4f}*{e}", cx, cy
    elif motion.preset == "pan_left":  # camera travels toward the left edge
        z = f"{1 + max(a, 0.05):.4f}"
        x, y = f"(iw-iw/zoom)*(1-{e})", cy
    else:  # pan_right
        z = f"{1 + max(a, 0.05):.4f}"
        x, y = f"(iw-iw/zoom)*({e})", cy
    return (f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={out_w}x{out_h}:fps={fps},"
            f"trim=end_frame={n},setpts=PTS-STARTPTS,setsar=1,format=yuv420p")


# --------------------------------------------------------------------------- safe zone guide
def render_safezone_guide(path: Path | str, background: Path | str | None = None,
                          zone: SafeZone = DEFAULT_SAFE_ZONE,
                          subtitle_band: tuple[int, int] | None = None) -> Path:
    """Draw the Shorts/Reels safe-zone guide (optionally over a preview frame)."""
    from PIL import Image, ImageDraw, ImageFont

    path = Path(path)
    if background:
        base = Image.open(background).convert("RGBA").resize((WIDTH, HEIGHT))
    else:
        base = Image.new("RGBA", (WIDTH, HEIGHT), (30, 34, 48, 255))
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    red = (255, 40, 40, 90)
    d.rectangle([0, 0, WIDTH, zone.top], fill=red)
    d.rectangle([0, HEIGHT - zone.bottom, WIDTH, HEIGHT], fill=red)
    d.rectangle([WIDTH - zone.right, zone.top, WIDTH, HEIGHT - zone.bottom], fill=red)
    d.rectangle([0, zone.top, zone.left, HEIGHT - zone.bottom], fill=(255, 40, 40, 50))
    x0, y0, x1, y1 = zone.content_box
    d.rectangle([x0, y0, x1, y1], outline=(60, 255, 120, 230), width=6)
    for i in (1, 2):
        gx = x0 + (x1 - x0) * i / 3
        gy = y0 + (y1 - y0) * i / 3
        d.line([gx, y0, gx, y1], fill=(255, 255, 255, 70), width=2)
        d.line([x0, gy, x1, gy], fill=(255, 255, 255, 70), width=2)
    if subtitle_band:
        top, bottom = subtitle_band
        d.rectangle([x0, top, x1, bottom], outline=(255, 220, 40, 230), width=5)

    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 40)
    except OSError:
        font = ImageFont.load_default()

    def label(text: str, xy: tuple[int, int]) -> None:
        d.text(xy, text, font=font, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))

    label(f"TOP UI  {zone.top}px", (zone.left + 20, zone.top // 2 - 20))
    label(f"BOTTOM UI  {zone.bottom}px (caption, handle, audio)", (zone.left + 20, HEIGHT - zone.bottom + 40))
    label("SAFE AREA", (x0 + 20, y0 + 20))
    if subtitle_band:
        label("subtitle band", (x0 + 20, subtitle_band[0] + 10))
    img = Image.alpha_composite(base, overlay).convert("RGB")
    side = Image.new("RGBA", (HEIGHT - zone.top - zone.bottom, 60), (0, 0, 0, 0))
    ImageDraw.Draw(side).text((20, 8), f"RIGHT UI {zone.right}px (like/comment/share)", font=font,
                              fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
    side = side.rotate(90, expand=True)
    img.paste(side, (WIDTH - zone.right + (zone.right - side.width) // 2, zone.top), side)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path
