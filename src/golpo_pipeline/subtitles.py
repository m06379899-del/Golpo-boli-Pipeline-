"""Bilingual (Bangla / English) subtitle parsing, validation and ASS generation.

Subtitles are burned in with ffmpeg's ``ass`` filter (libass + HarfBuzz), which
shapes Bengali conjuncts (যুক্তাক্ষর), re-orders pre-base vowel signs (ি ে ৈ)
and positions marks correctly. Never render Bangla with naive glyph-by-glyph
drawers.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from pathlib import Path

from .fonts import pick_font
from .specs import DEFAULT_SAFE_ZONE, HEIGHT, WIDTH, SafeZone

_TS = r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
_TIMING_RE = re.compile(rf"^\s*{_TS}\s*-->\s*{_TS}(?:\s+.*)?$")
_TAG_RE = re.compile(r"<[^>]+>")


class SubtitleError(ValueError):
    pass


@dataclass
class Cue:
    start: float
    end: float
    text: str
    index: int = 0
    words: list[dict] | None = None  # optional [{"start": s, "end": e, "text": w}]

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def _ts_to_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def read_text_utf8(path: Path | str) -> str:
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        raise SubtitleError(f"{path}: UTF-16 encoded; subtitles must be UTF-8")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SubtitleError(f"{path}: not valid UTF-8 ({exc})") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_srt(text: str) -> list[Cue]:
    cues: list[Cue] = []
    blocks = re.split(r"\n\s*\n", text.strip("\n"))
    for block in blocks:
        lines = [ln for ln in block.split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue
        idx = len(cues) + 1
        if lines[0].strip().isdigit() and len(lines) > 1 and "-->" in lines[1]:
            idx = int(lines[0].strip())
            lines = lines[1:]
        m = _TIMING_RE.match(lines[0])
        if not m:
            raise SubtitleError(f"Invalid SRT timing line: {lines[0]!r}")
        g = m.groups()
        start = _ts_to_seconds(*g[:4])
        end = _ts_to_seconds(*g[4:])
        body = "\n".join(ln.rstrip() for ln in lines[1:]).strip()
        cues.append(Cue(start, end, body, idx))
    return cues


def _coerce_time(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    m = re.match(rf"^{_TS}$", s)
    if m:
        return _ts_to_seconds(*m.groups())
    m = re.match(r"^(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?$", s)
    if m:
        mm, ss, ms = m.groups()
        return int(mm) * 60 + int(ss) + (int(ms.ljust(3, "0")) / 1000.0 if ms else 0.0)
    return float(s)


def parse_cues_json(data) -> list[Cue]:
    """Structured cues: list of {start, end, text[, words]} or {"cues": [...]}."""
    if isinstance(data, dict):
        data = data.get("cues", [])
    cues = []
    for i, c in enumerate(data, 1):
        cues.append(Cue(_coerce_time(c["start"]), _coerce_time(c["end"]), str(c.get("text", "")).strip(), i,
                        c.get("words")))
    return cues


def load_subtitles(path: Path | str) -> list[Cue]:
    path = Path(path)
    text = read_text_utf8(path)
    suffix = path.suffix.lower()
    if suffix == ".json":
        return parse_cues_json(json.loads(text))
    if suffix == ".vtt":
        text = re.sub(r"^WEBVTT[^\n]*\n", "", text)
    return parse_srt(text)


# ------------------------------------------------------------------ text metrics
def visible_length(text: str) -> int:
    """Count user-perceived characters (grapheme-ish): base chars + conjuncts, excluding
    combining marks/virama, whitespace and markup."""
    t = _TAG_RE.sub("", text)
    n = 0
    for ch in t:
        if ch.isspace():
            continue
        if unicodedata.category(ch) in ("Mn", "Mc", "Cf") and ch != "\u200d":
            # vowel signs are spacing in width terms but combining in category; count Mc
            if unicodedata.category(ch) == "Mc":
                n += 1
            continue
        n += 1
    return n


def is_bangla(text: str) -> bool:
    return any("\u0980" <= ch <= "\u09ff" for ch in text)


@dataclass
class SubtitleIssue:
    level: str  # fail | warn
    code: str
    message: str
    cue: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def validate_cues(cues: list[Cue], lang: str, total_duration: float | None = None,
                 max_cps: float | None = None, max_line_chars: int | None = None,
                 max_lines: int = 3) -> list[SubtitleIssue]:
    issues: list[SubtitleIssue] = []
    if max_cps is None:
        max_cps = 17.0 if lang == "bn" else 20.0
    if max_line_chars is None:
        max_line_chars = 32 if lang == "bn" else 36
    if not cues:
        issues.append(SubtitleIssue("warn", "subs_no_cues", "Subtitle file contains no cues"))
    prev: Cue | None = None
    for c in cues:
        if not c.text.strip():
            issues.append(SubtitleIssue("fail", "subs_empty_cue", f"Cue {c.index} is empty", c.index))
        if c.end <= c.start:
            issues.append(SubtitleIssue("fail", "subs_bad_timing", f"Cue {c.index} ends before it starts", c.index))
        if c.start < 0:
            issues.append(SubtitleIssue("fail", "subs_negative", f"Cue {c.index} has negative start", c.index))
        if prev is not None:
            if c.start < prev.start:
                issues.append(SubtitleIssue("warn", "subs_unordered", f"Cue {c.index} is out of order", c.index))
            if c.start < prev.end - 1e-3:
                issues.append(SubtitleIssue("fail", "subs_overlap",
                                            f"Cue {c.index} overlaps cue {prev.index} ({c.start:.2f}s < {prev.end:.2f}s)",
                                            c.index))
        if total_duration is not None and c.start >= total_duration + 0.05:
            issues.append(SubtitleIssue("warn", "subs_after_end",
                                        f"Cue {c.index} starts after video end ({total_duration:.2f}s)", c.index))
        elif total_duration is not None and c.end > total_duration + 0.25:
            issues.append(SubtitleIssue("warn", "subs_past_end",
                                        f"Cue {c.index} extends past video end ({c.end:.2f}s > {total_duration:.2f}s)",
                                        c.index))
        if c.duration > 0 and c.text.strip():
            cps = visible_length(c.text) / c.duration
            if cps > max_cps:
                issues.append(SubtitleIssue("warn", "subs_reading_speed",
                                            f"Cue {c.index} reading speed {cps:.1f} cps > {max_cps:.0f} cps", c.index))
        lines = c.text.split("\n")
        if len(lines) > max_lines:
            issues.append(SubtitleIssue("warn", "subs_too_many_lines", f"Cue {c.index} has {len(lines)} lines", c.index))
        for ln in lines:
            if visible_length(ln) > max_line_chars:
                issues.append(SubtitleIssue("warn", "subs_long_line",
                                            f"Cue {c.index} line longer than {max_line_chars} chars: {ln[:40]}…", c.index))
                break
        if lang == "bn" and c.text.strip() and not is_bangla(c.text):
            issues.append(SubtitleIssue("warn", "subs_lang_mismatch", f"Cue {c.index} has no Bangla characters", c.index))
        if lang == "en" and is_bangla(c.text):
            issues.append(SubtitleIssue("warn", "subs_lang_mismatch", f"Cue {c.index} contains Bangla characters", c.index))
        if "\ufffd" in c.text:
            issues.append(SubtitleIssue("fail", "subs_replacement_char", f"Cue {c.index} contains U+FFFD", c.index))
        prev = c
    return issues


# ------------------------------------------------------------------ ASS output
@dataclass
class SubtitleStyle:
    font: str | None = None
    font_size: int | None = None
    bold: bool = True
    primary_color: str = "#FFFFFF"
    highlight_color: str = "#FFD23F"
    outline_color: str = "#000000"
    back_color: str = "#000000"
    outline: float = 5.0
    shadow: float = 2.0
    box: bool = False           # BorderStyle 3 translucent box behind text
    box_opacity: float = 0.55
    position: str = "lower"     # lower | middle | upper  (all inside the safe area)
    margin_bottom: int | None = None  # distance from bottom edge for 'lower'
    highlight: str = "none"     # none | karaoke (word-by-word colour sweep)
    fade_ms: int = 80
    max_line_chars: int | None = None
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict | None) -> "SubtitleStyle":
        d = dict(d or {})
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__ and k != "extra"}
        return cls(**known)


def hex_to_ass(color: str, alpha: float = 0.0) -> str:
    """#RRGGBB -> &HAABBGGRR (ASS alpha: 00 opaque, FF transparent)."""
    c = color.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    r, g, b = c[0:2], c[2:4], c[4:6]
    a = int(round(max(0.0, min(1.0, alpha)) * 255))
    return f"&H{a:02X}{b.upper()}{g.upper()}{r.upper()}"


def ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def escape_ass_text(text: str) -> str:
    text = _TAG_RE.sub("", text)
    text = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    return text.replace("\n", "\\N")


def default_font_size(lang: str) -> int:
    return 68 if lang == "bn" else 64


def subtitle_band(style: SubtitleStyle, lang: str, zone: SafeZone = DEFAULT_SAFE_ZONE) -> tuple[int, int]:
    """Approximate vertical band (top, bottom) where subtitles are drawn."""
    fs = style.font_size or default_font_size(lang)
    band_h = int(fs * 1.35 * 2 + 20)
    if style.position == "middle":
        mid = HEIGHT // 2 + 120
        return mid - band_h // 2, mid + band_h // 2
    if style.position == "upper":
        top = zone.top + 40
        return top, top + band_h
    bottom = HEIGHT - (style.margin_bottom if style.margin_bottom is not None else zone.bottom + 40)
    return bottom - band_h, bottom


def _wrap_line(line: str, max_chars: int) -> list[str]:
    words = line.split()
    out, cur = [], ""
    for w in words:
        cand = (cur + " " + w).strip()
        if cur and visible_length(cand) > max_chars:
            out.append(cur)
            cur = w
        else:
            cur = cand
    if cur:
        out.append(cur)
    return out or [line]


def wrap_text(text: str, max_chars: int) -> str:
    lines: list[str] = []
    for ln in text.split("\n"):
        lines.extend(_wrap_line(ln, max_chars))
    return "\n".join(lines)


def _karaoke_text(cue: Cue) -> str:
    """Word-by-word colour sweep using ASS karaoke tags (kf)."""
    parts = []
    if cue.words:
        t = cue.start
        for w in cue.words:
            ws, we = float(w["start"]), float(w["end"])
            if ws > t + 0.005:
                parts.append(f"{{\\kf{int(round((ws - t) * 100))}}}")
            parts.append(f"{{\\kf{max(1, int(round((we - ws) * 100)))}}}{escape_ass_text(str(w['text']))} ")
            t = we
        return "".join(parts).rstrip()
    words = cue.text.replace("\n", " \\N ").split()
    if not words:
        return ""
    total_cs = max(1, int(round(cue.duration * 100)))
    weights = [max(1, visible_length(w)) for w in words]
    sw = sum(weights)
    out = []
    for w, wt in zip(words, weights):
        k = max(1, int(round(total_cs * wt / sw)))
        if w == "\\N":
            out.append("\\N")
        else:
            out.append(f"{{\\kf{k}}}{escape_ass_text(w)} ")
    return "".join(out).rstrip()


def build_ass(cues: list[Cue], lang: str, style: SubtitleStyle | None = None,
              zone: SafeZone = DEFAULT_SAFE_ZONE, title: str = "Golpo Boli") -> tuple[str, str]:
    """Return (ass_text, font_family_used)."""
    style = style or SubtitleStyle()
    font = pick_font(lang, style.font)
    fs = style.font_size or default_font_size(lang)
    margin_l = zone.left + 20
    margin_r = zone.right + 20
    if style.position == "upper":
        alignment, margin_v = 8, zone.top + 40
    elif style.position == "middle":
        alignment, margin_v = 5, 0
    else:
        alignment = 2
        margin_v = style.margin_bottom if style.margin_bottom is not None else zone.bottom + 40
    border_style = 3 if style.box else 1
    back = hex_to_ass(style.back_color, 1.0 - style.box_opacity) if style.box else hex_to_ass("#000000", 0.4)
    primary = hex_to_ass(style.primary_color)
    secondary = hex_to_ass(style.highlight_color) if style.highlight == "karaoke" else primary
    if style.highlight == "karaoke":
        # karaoke: unsung text uses SecondaryColour, sung uses PrimaryColour
        primary, secondary = hex_to_ass(style.highlight_color), hex_to_ass(style.primary_color)
    bold = -1 if style.bold else 0
    header = f"""[Script Info]
; Generated by golpo-pipeline for {title} ({lang})
Title: {title} [{lang}]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{fs},{primary},{secondary},{hex_to_ass(style.outline_color)},{back},{bold},0,0,0,100,100,0,0,{border_style},{style.outline:g},{style.shadow:g},{alignment},{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    max_chars = style.max_line_chars or (26 if lang == "bn" else 30)
    events = []
    for c in cues:
        if not c.text.strip() or c.end <= c.start:
            continue
        wrapped = wrap_text(c.text, max_chars)
        if style.highlight == "karaoke":
            body = _karaoke_text(Cue(c.start, c.end, wrapped, c.index, c.words))
        else:
            body = escape_ass_text(wrapped)
        tags = ""
        if style.fade_ms > 0:
            tags += f"\\fad({style.fade_ms},{style.fade_ms})"
        if style.position == "middle":
            tags += f"\\pos({(zone.left + WIDTH - zone.right) // 2},{HEIGHT // 2 + 120})"
        prefix = f"{{{tags}}}" if tags else ""
        events.append(f"Dialogue: 0,{ass_time(c.start)},{ass_time(c.end)},Default,,0,0,0,,{prefix}{body}")
    return header + "\n".join(events) + "\n", font


def write_ass(cues: list[Cue], lang: str, path: Path | str, style: SubtitleStyle | None = None,
              zone: SafeZone = DEFAULT_SAFE_ZONE, title: str = "Golpo Boli") -> tuple[Path, str]:
    text, font = build_ass(cues, lang, style, zone, title)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path, font
