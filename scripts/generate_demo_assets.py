#!/usr/bin/env python3
"""Generate synthetic demo assets for the Golpo Boli pipeline (no external downloads).

Creates under examples/demo/assets/:
  scene1_orbits.png      1920x1080 illustration (wide -> exercises contain_blur / cover)
  scene2_atom.png        1080x1080 illustration (square)
  scene3_prism.mp4       1280x720 animated clip (light through a prism)
  scene4_ocean.png       1080x1920 illustration (already vertical)
  logo_golpo_boli.png    channel watermark (alpha)
  badge_ep01.png         episode badge (alpha)
  callout_orbit.png      science diagram callout (alpha)
  voice_bn.wav / voice_en.wav  synthetic "voiceover" tone bursts (placeholder, not real speech)
  music.wav              soft background pad
  subs_bn.srt / subs_en.srt    Bangla and English subtitles

Usage: python scripts/generate_demo_assets.py [--out examples/demo/assets]
"""
from __future__ import annotations

import argparse
import math
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]


def font(size: int, bold: bool = True):
    for name in ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def bengali_font(size: int):
    for p in (Path.home() / ".local/share/fonts/golpo/NotoSansBengali-Bold.ttf",
              Path("/usr/share/sand-box-stock-fonts/truetype/noto/NotoSansBengali-Bold.ttf")):
        if p.exists():
            return ImageFont.truetype(str(p), size, layout_engine=ImageFont.Layout.RAQM)
    return font(size)


def gradient(w: int, h: int, top, bottom) -> Image.Image:
    t = np.linspace(0, 1, h)[:, None, None]
    arr = (np.array(top)[None, None, :] * (1 - t) + np.array(bottom)[None, None, :] * t)
    arr = np.repeat(arr, w, axis=1).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def stars(d: ImageDraw.ImageDraw, w: int, h: int, n: int, seed: int) -> None:
    rng = np.random.default_rng(seed)
    for x, y, r in zip(rng.uniform(0, w, n), rng.uniform(0, h, n), rng.uniform(1, 3.5, n)):
        c = int(rng.uniform(170, 255))
        d.ellipse([x - r, y - r, x + r, y + r], fill=(c, c, min(255, c + 20)))


def glow_circle(img: Image.Image, cx, cy, r, color, glow=40) -> None:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.ellipse([cx - r * 1.6, cy - r * 1.6, cx + r * 1.6, cy + r * 1.6], fill=color + (110,))
    layer = layer.filter(ImageFilter.GaussianBlur(glow))
    img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"), (0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)


def scene_orbits(path: Path) -> None:
    w, h = 1920, 1080
    img = gradient(w, h, (8, 10, 40), (30, 20, 80))
    stars(ImageDraw.Draw(img), w, h, 260, 1)
    cx, cy = w // 2, h // 2
    d = ImageDraw.Draw(img)
    for rx, ry in ((300, 170), (520, 290), (760, 420)):
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], outline=(120, 150, 230), width=4)
    glow_circle(img, cx, cy, 110, (255, 200, 60), 50)
    d = ImageDraw.Draw(img)
    for (rx, ry, ang, r, col) in ((300, 170, 0.6, 34, (90, 170, 255)), (520, 290, 2.4, 48, (230, 110, 80)),
                                  (760, 420, 4.1, 40, (120, 220, 170))):
        px, py = cx + rx * math.cos(ang), cy + ry * math.sin(ang)
        d.ellipse([px - r, py - r, px + r, py + r], fill=col)
    img.save(path)


def scene_atom(path: Path) -> None:
    w = h = 1080
    img = gradient(w, h, (10, 40, 60), (5, 15, 35))
    cx = cy = w // 2
    for ang in (0, 60, 120):
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.ellipse([cx - 420, cy - 160, cx + 420, cy + 160], outline=(120, 230, 255, 230), width=10)
        layer = layer.rotate(ang, center=(cx, cy), resample=Image.BICUBIC)
        img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    d = ImageDraw.Draw(img)
    for i, col in enumerate(((255, 90, 90), (255, 210, 80), (120, 160, 255), (200, 120, 255))):
        ox = (i % 2) * 50 - 25
        oy = (i // 2) * 50 - 25
        d.ellipse([cx + ox - 30, cy + oy - 30, cx + ox + 30, cy + oy + 30], fill=col)
    for ang, orb in ((0.8, 0), (2.9, 60), (5.0, 120)):
        ex, ey = 420 * math.cos(ang), 160 * math.sin(ang)
        a = math.radians(orb)
        px, py = cx + ex * math.cos(a) - ey * math.sin(a), cy + ex * math.sin(a) + ey * math.cos(a)
        d.ellipse([px - 26, py - 26, px + 26, py + 26], fill=(180, 255, 240))
    img.save(path)


def scene_ocean(path: Path) -> None:
    w, h = 1080, 1920
    img = gradient(w, h, (10, 60, 110), (2, 8, 30))
    d = ImageDraw.Draw(img)
    rng = np.random.default_rng(7)
    for _ in range(120):
        x, y, r = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(2, 7)
        d.ellipse([x - r, y - r, x + r, y + r], fill=(120, 200, 230))
    for jx, jy, s, col in ((300, 600, 1.0, (120, 240, 255)), (760, 900, 1.3, (255, 150, 230)),
                           (480, 1250, 0.8, (160, 255, 200))):
        rw, rh = 150 * s, 100 * s
        d.pieslice([jx - rw, jy - rh, jx + rw, jy + rh], 180, 360, fill=col)
        for k in range(5):
            x0 = jx - rw + k * rw / 2
            d.line([(x0 + rw / 4, jy), (x0 + rw / 4 + 20 * math.sin(k), jy + 260 * s)], fill=col, width=int(6 * s))
    d.polygon([(420, h), (500, 1620), (600, 1620), (680, h)], fill=(60, 40, 40))
    d.ellipse([440, 1560, 660, 1660], fill=(255, 140, 40))
    img.save(path)


def scene_prism_video(path: Path, seconds: float = 6.0, fps: int = 24) -> None:
    """Animated 1280x720 clip: a white beam enters a prism and the spectrum fans out."""
    w, h = 1280, 720
    n = int(seconds * fps)
    proc = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                             "-crf", "18", str(path)], stdin=subprocess.PIPE)
    colors = [(255, 60, 60), (255, 160, 40), (255, 240, 60), (80, 220, 90), (60, 140, 255), (90, 70, 220), (170, 80, 230)]
    for i in range(n):
        t = i / max(1, n - 1)
        img = gradient(w, h, (25, 25, 35), (8, 8, 14))
        d = ImageDraw.Draw(img)
        apex, bl, br = (640, 200), (470, 520), (810, 520)
        d.polygon([apex, bl, br], fill=(70, 90, 120), outline=(190, 210, 240))
        d.line([(0, 400), (545, 380)], fill=(255, 255, 255), width=14)
        spread = 0.15 + 0.85 * t
        for k, col in enumerate(colors):
            ang = math.radians(-12 + k * 5.5 * spread + 6)
            x1, y1 = 720, 380 + k * 4
            length = 560
            d.line([(x1, y1), (x1 + length * math.cos(ang), y1 + length * math.sin(ang) + 60 * t)], fill=col, width=12)
        proc.stdin.write(img.tobytes())
    proc.stdin.close()
    proc.wait()


def logo(path: Path) -> None:
    w, h = 520, 150
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=40, fill=(10, 14, 40, 190), outline=(255, 210, 63, 255), width=5)
    d.ellipse([22, 25, 122, 125], fill=(255, 190, 50, 255))
    d.ellipse([52, 50, 92, 100], fill=(10, 14, 40, 255))
    d.text((145, 22), "Golpo Boli", font=font(52), fill=(255, 255, 255, 255))
    d.text((147, 88), "গল্প বলি", font=bengali_font(40), fill=(255, 210, 63, 255))
    img.save(path)


def badge(path: Path) -> None:
    s = 220
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([6, 6, s - 6, s - 6], fill=(220, 50, 70, 230), outline=(255, 255, 255, 255), width=8)
    d.text((s / 2, 78), "EP", font=font(44), fill="white", anchor="mm")
    d.text((s / 2, 140), "01", font=font(72), fill="white", anchor="mm")
    img.save(path)


def callout(path: Path) -> None:
    w, h = 640, 200
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, w - 4, h - 4], radius=30, fill=(255, 255, 255, 225), outline=(40, 90, 200, 255), width=6)
    d.ellipse([40, 60, 120, 140], outline=(230, 120, 30, 255), width=8)
    d.ellipse([70, 90, 90, 110], fill=(230, 120, 30, 255))
    d.line([(150, 100), (600, 100)], fill=(40, 90, 200, 255), width=4)
    d.text((170, 40), "orbit = closed path", font=font(40), fill=(20, 30, 60, 255))
    d.text((170, 115), "gravity keeps planets circling", font=font(30, bold=False), fill=(20, 30, 60, 255))
    img.save(path)


def write_wav(path: Path, data: np.ndarray, sr: int = 48000) -> None:
    pcm = (np.clip(data, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1 if pcm.ndim == 1 else pcm.shape[1])
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def voice(path: Path, segments: list[tuple[float, float]], total: float, base_hz: float, sr: int = 48000) -> None:
    """Placeholder voiceover: syllable-like tone bursts inside the given [start, end] windows."""
    t = np.arange(int(total * sr)) / sr
    out = np.zeros_like(t)
    rng = np.random.default_rng(int(base_hz))
    for s, e in segments:
        tt = np.arange(s, e - 0.08, 0.22)
        for k, st in enumerate(tt):
            dur = 0.17
            idx = (t >= st) & (t < st + dur)
            lt = t[idx] - st
            f = base_hz * (1 + 0.12 * math.sin(k * 1.7)) * (1 - 0.08 * lt / dur)
            env = np.sin(np.pi * lt / dur) ** 1.5
            tone = np.sin(2 * np.pi * f * lt) + 0.45 * np.sin(4 * np.pi * f * lt) + 0.2 * np.sin(6 * np.pi * f * lt)
            out[idx] += 0.35 * env * tone * rng.uniform(0.8, 1.0)
    write_wav(path, out, sr)


def music(path: Path, total: float = 30.0, sr: int = 48000) -> None:
    t = np.arange(int(total * sr)) / sr
    chord = [220.0, 277.18, 329.63, 440.0]
    out = sum(np.sin(2 * np.pi * f * t + i) for i, f in enumerate(chord)) / len(chord)
    out *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.25 * t) ** 2
    # gentle pulse
    pulse = (np.sin(2 * np.pi * 2.0 * t) > 0.9).astype(float)
    out += 0.15 * pulse * np.sin(2 * np.pi * 880 * t)
    write_wav(path, 0.5 * out, sr)


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


BN_CUES = [
    (0.3, 3.6, "সৌরজগতের গ্রহগুলো কেন সূর্যের চারপাশে ঘোরে?"),
    (3.9, 7.6, "প্রতিটি গ্রহ সোজা পথে ছুটে যেতে চায়,"),
    (7.9, 11.6, "কিন্তু সূর্যের মাধ্যাকর্ষণ তাদের টেনে রাখে।"),
    (11.9, 15.4, "তাই তারা ঘূরতে ঘূরতে কক্ষপথে ঘোরে।"),
    (15.7, 19.2, "তুমি কি জানো চাঁদ কেন পৃথিবীর চারপাশে ঘোরে?"),
]
EN_CUES = [
    (0.3, 3.6, "Why do the planets keep circling the Sun?"),
    (3.9, 7.6, "Every planet wants to fly off\nin a straight line,"),
    (7.9, 11.6, "but the Sun's gravity keeps pulling it back."),
    (11.9, 15.4, "So they keep falling around it in orbits."),
    (15.7, 19.2, "Can you guess why the Moon orbits the Earth?"),
]


def write_srt(path: Path, cues) -> None:
    lines = []
    for i, (s, e, text) in enumerate(cues, 1):
        lines += [str(i), f"{srt_time(s)} --> {srt_time(e)}", text, ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "examples" / "demo" / "assets"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    scene_orbits(out / "scene1_orbits.png")
    scene_atom(out / "scene2_atom.png")
    scene_prism_video(out / "scene3_prism.mp4")
    scene_ocean(out / "scene4_ocean.png")
    logo(out / "logo_golpo_boli.png")
    badge(out / "badge_ep01.png")
    callout(out / "callout_orbit.png")
    windows = [(s, e) for s, e, _ in BN_CUES]
    voice(out / "voice_bn.wav", windows, 19.6, 150.0)
    voice(out / "voice_en.wav", windows, 19.6, 125.0)
    music(out / "music.wav")
    write_srt(out / "subs_bn.srt", BN_CUES)
    write_srt(out / "subs_en.srt", EN_CUES)
    print(f"Demo assets written to {out}")
    for p in sorted(out.iterdir()):
        print(f"  {p.name:28s} {p.stat().st_size:>9d} B")


if __name__ == "__main__":
    main()
