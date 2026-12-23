import json
import shutil

import pytest

from golpo_pipeline.qa import QAThresholds, mp4_top_level_boxes, post_render, preflight


def _status(report, name):
    return [c["status"] for c in report["checks"] if c["name"] == name]


def test_preflight_demo_ok(demo_manifest):
    rep = preflight(demo_manifest)
    assert rep["status"] in ("pass", "warn")
    assert rep["counts"]["fail"] == 0
    assert "pass" in _status(rep, "bangla_font")


def test_preflight_missing_file(demo_manifest, tmp_path):
    d = json.loads(demo_manifest.read_text())
    d["base_dir"] = str(demo_manifest.parent / "assets")
    d["scenes"][0]["source"] = "does_not_exist.png"
    p = tmp_path / "m.json"
    p.write_text(json.dumps(d))
    rep = preflight(p)
    assert rep["status"] == "fail"
    assert any("does_not_exist" in c["message"] for c in rep["checks"])


def test_preflight_bad_subtitles(demo_manifest, tmp_path):
    assets = tmp_path / "assets"
    shutil.copytree(demo_manifest.parent / "assets", assets)
    (assets / "subs_en.srt").write_text(
        "1\n00:00:00,000 --> 00:00:03,000\nHello\n\n2\n00:00:02,000 --> 00:00:04,000\n\n", encoding="utf-8")
    d = json.loads(demo_manifest.read_text())
    d["base_dir"] = "assets"
    p = tmp_path / "m.json"
    p.write_text(json.dumps(d))
    rep = preflight(p, "en")
    msgs = " ".join(c["message"] for c in rep["checks"])
    assert rep["status"] == "fail" and "overlaps" in msgs and "empty" in msgs


def test_preflight_non_utf8_subtitles(demo_manifest, tmp_path):
    assets = tmp_path / "assets"
    shutil.copytree(demo_manifest.parent / "assets", assets)
    (assets / "subs_bn.srt").write_bytes("1\n00:00:00,000 --> 00:00:02,000\nবাংলা\n".encode("utf-16"))
    d = json.loads(demo_manifest.read_text())
    p = tmp_path / "m.json"
    p.write_text(json.dumps(d))
    rep = preflight(p, "bn")
    assert any(c["name"] == "subtitles_bn_encoding" and c["status"] == "fail" for c in rep["checks"])


def test_preflight_invalid_schema(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{not json")
    assert preflight(p)["status"] == "fail"


@pytest.mark.integration
def test_post_render_demo_passes(rendered):
    out, results = rendered
    for lg in ("bn", "en"):
        rep = post_render(results[lg].output)
        fails = [c for c in rep["checks"] if c["status"] == "fail"]
        assert not fails, fails
        assert rep["metrics"]["resolution"] == "1080x1920"
        assert abs(rep["metrics"]["integrated_lufs"] + 14) <= 1.5


@pytest.mark.integration
def test_post_render_detects_problems(rendered, tmp_path):
    from golpo_pipeline.ffmpeg_utils import ffmpeg
    out, results = rendered
    bad = tmp_path / "bad.mp4"
    ffmpeg(["-i", results["en"].output, "-vf", "scale=720:1280", "-an", "-c:v", "libx264", str(bad)])
    rep = post_render(bad)
    assert rep["status"] == "fail"
    assert "fail" in _status(rep, "resolution")
    assert "fail" in _status(rep, "audio_stream")
    assert "fail" in _status(rep, "faststart")  # no +faststart


def test_post_render_missing_file(tmp_path):
    assert post_render(tmp_path / "nope.mp4")["status"] == "fail"


def test_duration_thresholds():
    th = QAThresholds(min_duration=1, max_duration=90)
    assert th.max_duration == 90


def test_boxes_parser_on_non_mp4(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"")
    assert mp4_top_level_boxes(p) == []
