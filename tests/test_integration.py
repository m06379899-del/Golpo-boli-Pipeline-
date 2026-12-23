import json
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from golpo_pipeline.batch import run_batch
from golpo_pipeline.cli import main
from golpo_pipeline.ffmpeg_utils import ffmpeg
from golpo_pipeline.render import render_episode
from golpo_pipeline.subtitles import Cue, SubtitleStyle, write_ass

pytestmark = pytest.mark.integration


def test_render_outputs_and_sidecars(rendered):
    out, results = rendered
    for lg in ("bn", "en"):
        r = results[lg]
        assert r.status == "rendered"
        assert (out / f"demo-ep01-orbits_{lg}.mp4").exists()
        sc = json.loads((out / f"demo-ep01-orbits_{lg}.render.json").read_text())
        assert sc["input_hash"] == r.input_hash
    assert results["bn"].font and "Bengali" in results["bn"].font or results["bn"].font in ("Mina", "Atma")


def test_video_scene_not_frozen(rendered):
    """Regression: video scenes must keep playing (zoompan d=1 for video inputs)."""
    out, _ = rendered
    stitched = out / ".work" / "demo-ep01-orbits_en" / "stitched.mp4"
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", "10", "-t", "3", "-i", str(stitched), "-vf",
                          "freezedetect=n=0.003:d=1", "-an", "-f", "null", "-"], capture_output=True, text=True).stderr
    assert "freeze_start" not in err


def _crop_sub_band(video, t, png):
    ffmpeg(["-ss", str(t), "-i", str(video), "-frames:v", "1", str(png)])
    im = Image.open(png).convert("L").crop((60, 1150, 900, 1470))
    return np.asarray(im).astype(float)


def _reference(text, layout):
    font = ImageFont.truetype("/home/box/.local/share/fonts/golpo/NotoSansBengali-Bold.ttf", 68, layout_engine=layout)
    img = Image.new("L", (840, 320), 0)
    ImageDraw.Draw(img).text((20, 40), text, font=font, fill=255)
    return np.asarray(img) > 96


def _iou_best(mask_a, mask_b):
    """Best IoU over small shifts (alignment-tolerant)."""
    best = 0.0
    for dy in range(-12, 13, 2):
        for dx in range(-12, 13, 2):
            b = np.roll(np.roll(mask_b, dy, 0), dx, 1)
            inter = np.logical_and(mask_a, b).sum()
            union = np.logical_or(mask_a, b).sum()
            best = max(best, inter / union if union else 0)
    return best


def test_bangla_subtitles_are_shaped(rendered, tmp_path):
    """Burned-in Bangla must match HarfBuzz/raqm shaping, not naive glyph-by-glyph output."""
    out, results = rendered
    from pathlib import Path
    font_path = Path("/home/box/.local/share/fonts/golpo/NotoSansBengali-Bold.ttf")
    if not font_path.exists():
        pytest.skip("reference font not present")
    text = "ক্ষুদ্র গ্রহ ও জ্ঞান"
    ass, _ = write_ass([Cue(0, 3, text, 1)], "bn", tmp_path / "s.ass", SubtitleStyle(fade_ms=0))
    bg = tmp_path / "bg.mp4"
    ffmpeg(["-f", "lavfi", "-i", "color=black:s=1080x1920:d=3:r=30", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(bg)])
    burned = tmp_path / "burned.mp4"
    ffmpeg(["-i", str(bg), "-vf", f"ass={ass}", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(burned)])
    frame = _crop_sub_band(burned, 1.5, tmp_path / "f.png")
    mask = frame > 96
    raqm = _reference(text, ImageFont.Layout.RAQM)
    basic = _reference(text, ImageFont.Layout.BASIC)
    # compare widths: shaped text is narrower than unshaped (pre-base vowels reordered, conjuncts merged)
    def width(m):
        cols = np.where(m.any(axis=0))[0]
        return cols[-1] - cols[0]
    w_burn, w_raqm, w_basic = width(mask), width(raqm), width(basic)
    assert w_basic > w_raqm * 1.05
    assert abs(w_burn - w_raqm) < abs(w_burn - w_basic)


def test_batch_resume_and_isolation(demo_manifest, tmp_path):
    out = tmp_path / "batch"
    s1 = run_batch([demo_manifest.parent], out, lang="all", workers=2, log=lambda *_: None)
    assert s1["counts"]["rendered"] == 2 and s1["counts"]["failed"] == 0
    s2 = run_batch([demo_manifest.parent], out, lang="all", resume=True, log=lambda *_: None)
    assert s2["counts"]["skipped"] == 2
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": "1.0", "episode_id": "broken"}))
    s3 = run_batch([demo_manifest, bad], out, lang="bn", resume=True, log=lambda *_: None)
    assert s3["counts"]["failed"] == 1 and s3["counts"]["skipped"] == 1
    assert (out / "batch_report.json").exists()
    s4 = run_batch([demo_manifest.parent], tmp_path / "dry", dry_run=True, log=lambda *_: None)
    assert s4["counts"]["planned"] == 2 and not (tmp_path / "dry" / "demo-ep01-orbits_bn.mp4").exists()


def test_cli_commands(demo_manifest, tmp_path):
    assert main(["fonts"]) == 0
    assert main(["qa", str(demo_manifest)]) == 0
    assert main(["safezone-preview", "--out", str(tmp_path / "sz.png")]) == 0
    assert (tmp_path / "sz.png").exists()
    assert main(["render", str(demo_manifest), "--lang", "en", "--out", str(tmp_path / "o"), "--dry-run"]) == 0
