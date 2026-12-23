import pytest

from golpo_pipeline.subtitles import (Cue, SubtitleError, SubtitleStyle, ass_time, build_ass, escape_ass_text,
                                      hex_to_ass, is_bangla, load_subtitles, parse_cues_json, parse_srt,
                                      read_text_utf8, validate_cues, visible_length, wrap_text)

BN = "সৌরজগতের গ্রহগুলো কেন সূর্যের চারপাশে ঘোরে?"

SRT = """1
00:00:00,300 --> 00:00:03,600
প্রথম লাইন

2
00:00:03,900 --> 00:00:07,600
second
line
"""


def test_parse_srt():
    cues = parse_srt(SRT)
    assert len(cues) == 2
    assert cues[0].start == pytest.approx(0.3) and cues[0].end == pytest.approx(3.6)
    assert cues[0].text == "প্রথম লাইন"
    assert cues[1].text == "second\nline"


def test_parse_srt_bad_timing():
    with pytest.raises(SubtitleError):
        parse_srt("1\nnot a timing\nhello\n")


def test_structured_cues():
    cues = parse_cues_json({"cues": [{"start": "00:00:01,000", "end": 2.5, "text": "hi"}]})
    assert cues[0].start == 1.0 and cues[0].end == 2.5


def test_utf16_rejected(tmp_path):
    p = tmp_path / "x.srt"
    p.write_bytes(SRT.encode("utf-16"))
    with pytest.raises(SubtitleError):
        read_text_utf8(p)


def test_load_demo_bn(demo_manifest):
    cues = load_subtitles(demo_manifest.parent / "assets" / "subs_bn.srt")
    assert len(cues) == 5 and is_bangla(cues[0].text)


def test_visible_length_counts_conjuncts():
    # ক্ষুদ্র = ক্ষ (2) + দ্র (2) ; vowel sign u and virama not counted separately
    assert visible_length("ক্ষুদ্র") == 4
    assert visible_length("abc de") == 5


def test_validation_overlap_empty_speed():
    cues = [Cue(0, 2, "ok", 1), Cue(1.5, 3, "", 2), Cue(3, 3.2, "this cue is far too fast for anyone to read comfortably", 3)]
    issues = validate_cues(cues, "en")
    codes = {i.code for i in issues}
    assert "subs_overlap" in codes and "subs_empty_cue" in codes and "subs_reading_speed" in codes
    assert any(i.level == "fail" for i in issues if i.code == "subs_overlap")


def test_validation_past_end():
    issues = validate_cues([Cue(8, 12, "late", 1)], "en", total_duration=10)
    assert any(i.code == "subs_past_end" for i in issues)


def test_ass_helpers():
    assert ass_time(65.456) == "0:01:05.46"
    assert hex_to_ass("#FFD23F") == "&H003FD2FF"
    assert escape_ass_text("a{b}\nc") == "a\\{b\\}\\Nc"


def test_wrap_text():
    wrapped = wrap_text(BN, 26)
    assert "\n" in wrapped
    assert wrapped.replace("\n", " ") == BN


def test_build_ass_bangla_uses_bangla_font_and_safe_margins():
    text, font = build_ass([Cue(0.3, 3.6, BN, 1)], "bn")
    assert "PlayResX: 1080" in text and "PlayResY: 1920" in text
    assert font in text
    style = [ln for ln in text.splitlines() if ln.startswith("Style: Default")][0].split(",")
    assert style[2] and int(style[19]) >= 80 and int(style[20]) >= 180  # left/right margins clear UI
    assert int(style[21]) >= 420  # bottom margin above bottom UI
    assert "\\N" in text  # wrapped


def test_build_ass_english_box_style():
    text, font = build_ass([Cue(0, 2, "Hello world", 1)], "en", SubtitleStyle(box=True))
    style = [ln for ln in text.splitlines() if ln.startswith("Style: Default")][0].split(",")
    assert style[15] == "3"  # BorderStyle 3 = box


def test_karaoke_tags():
    text, _ = build_ass([Cue(0, 2, "one two three", 1)], "en", SubtitleStyle(highlight="karaoke"))
    assert text.count("\\kf") == 3
