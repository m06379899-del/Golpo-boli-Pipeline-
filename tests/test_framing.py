import pytest

from golpo_pipeline.framing import (FramingSpec, MotionSpec, cover_crop_box, framing_filtergraph,
                                    ken_burns_filter, render_safezone_guide)
from golpo_pipeline.specs import DEFAULT_SAFE_ZONE, HEIGHT, WIDTH


def test_cover_crop_wide_source_center():
    w, h, x, y = cover_crop_box(1920, 1080)
    assert h == 1080 and w == 608
    assert x == (1920 - 608) // 2 and y == 0


def test_cover_crop_focal_point_moves_window():
    _, _, x_left, _ = cover_crop_box(1920, 1080, 0.0, 0.5)
    _, _, x_right, _ = cover_crop_box(1920, 1080, 1.0, 0.5)
    assert x_left == 0 and x_right == 1920 - 608


def test_cover_crop_tall_source():
    w, h, x, y = cover_crop_box(1080, 2400, 0.5, 1.0)
    assert w == 1080 and h == 1920 and y == 480


@pytest.mark.parametrize("mode", ["cover", "contain_blur", "letterbox"])
def test_framing_graph_modes(mode):
    g = framing_filtergraph("0:v", "out", FramingSpec(mode), scale=2)
    assert g.endswith("[out]") and "2160:3840" in g
    if mode == "contain_blur":
        assert "boxblur" in g and "split=2" in g
    if mode == "letterbox":
        assert "pad=" in g


def test_invalid_framing_and_motion():
    with pytest.raises(ValueError):
        FramingSpec("stretch").validate()
    with pytest.raises(ValueError):
        FramingSpec("cover", 1.5, 0.5).validate()
    with pytest.raises(ValueError):
        MotionSpec("spin").validate()


@pytest.mark.parametrize("preset", ["static", "zoom_in", "zoom_out", "pan_left", "pan_right"])
def test_ken_burns_presets(preset):
    f = ken_burns_filter(120, MotionSpec(preset))
    assert f.startswith("zoompan=") and ":d=120:" in f and f"s={WIDTH}x{HEIGHT}" in f
    assert "trim=end_frame=120" in f


def test_safe_zone_model():
    x0, y0, x1, y1 = DEFAULT_SAFE_ZONE.content_box
    assert (x0, y0) == (60, 220)
    assert (x1, y1) == (WIDTH - 180, HEIGHT - 420)


def test_safezone_guide_render(tmp_path):
    p = render_safezone_guide(tmp_path / "guide.png", subtitle_band=(1180, 1460))
    from PIL import Image
    assert Image.open(p).size == (WIDTH, HEIGHT)
