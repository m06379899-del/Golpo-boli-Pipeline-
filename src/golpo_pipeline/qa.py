"""Automated QA: pre-flight manifest checks and post-render technical checks."""
from __future__ import annotations

import json
import re
import struct
import subprocess
from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path

from .ffmpeg_utils import ffprobe_json
from .fonts import bangla_fonts, ensure_fonts_registered, family_supports_bangla
from .manifest import ManifestError, load_manifest, load_manifest_data, validate_manifest_data, scene_durations, timeline_duration
from .render import load_variant_cues
from .specs import HEIGHT, WIDTH
from .subtitles import SubtitleError, read_text_utf8, validate_cues


@dataclass
class Check:
    name: str
    status: str  # pass | warn | fail | info
    message: str
    value: object = None

    def to_dict(self) -> dict:
        return asdict(self)


def overall_status(checks: list[Check]) -> str:
    if any(c.status == "fail" for c in checks):
        return "fail"
    if any(c.status == "warn" for c in checks):
        return "warn"
    return "pass"


def _report(kind: str, target: str, checks: list[Check], extra: dict | None = None) -> dict:
    rep = {
        "kind": kind,
        "target": target,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": overall_status(checks),
        "counts": {s: sum(1 for c in checks if c.status == s) for s in ("pass", "warn", "fail", "info")},
        "checks": [c.to_dict() for c in checks],
    }
    if extra:
        rep.update(extra)
    return rep


# ------------------------------------------------------------------ pre-flight
def preflight(manifest_path: Path | str, lang: str = "all") -> dict:
    manifest_path = Path(manifest_path)
    checks: list[Check] = []
    try:
        data = load_manifest_data(manifest_path)
    except (ManifestError, OSError) as exc:
        checks.append(Check("manifest_parse", "fail", str(exc)))
        return _report("preflight", str(manifest_path), checks)
    errors, warnings = validate_manifest_data(data)
    for e in errors:
        checks.append(Check("manifest_schema", "fail", e))
    for w in warnings:
        checks.append(Check("manifest_schema", "warn", w))
    if errors:
        return _report("preflight", str(manifest_path), checks)
    checks.append(Check("manifest_schema", "pass", f"schema_version {data.get('schema_version')} valid"))
    m = load_manifest(manifest_path)

    langs = [lg for lg in ("bn", "en") if lg in m.variants] if lang == "all" else [lang]
    for lg in langs:
        if lg not in m.variants:
            checks.append(Check(f"variant_{lg}", "fail", f"manifest has no '{lg}' variant"))

    for label, p in m.referenced_files(None if lang == "all" else lang):
        if p.exists():
            checks.append(Check("file_exists", "pass", f"{label}: {p.name}", str(p)))
        else:
            checks.append(Check("file_exists", "fail", f"{label} missing: {p}", str(p)))

    if "bn" in langs:
        ensure_fonts_registered()
        fonts = bangla_fonts()
        if fonts:
            names = sorted({f.family for f in fonts})
            checks.append(Check("bangla_font", "pass", "Bangla-capable fonts: " + ", ".join(names), names))
        else:
            checks.append(Check("bangla_font", "fail", "No Bangla-capable font installed (need e.g. Noto Sans Bengali)"))
        for lg in langs:
            if lg == "bn":
                pref = m.variants[lg].subtitle_style.get("font")
                if pref and not family_supports_bangla(pref):
                    checks.append(Check("bangla_font", "warn",
                                        f"Requested Bangla subtitle font '{pref}' is unavailable or lacks Bangla glyphs; fallback will be used"))

    total = None
    try:
        if all(s.source.exists() for s in m.scenes):
            durs = scene_durations(m)
            total = timeline_duration(durs, m.scenes)
            for i, sc in enumerate(m.scenes[:-1]):
                if sc.transition_type == "crossfade" and sc.transition_duration >= min(durs[i], durs[i + 1]):
                    checks.append(Check("transitions", "fail",
                                        f"scene {sc.id}: crossfade {sc.transition_duration}s is not shorter than adjacent scenes"))
            st = "pass" if 5 <= total <= 60 else "warn"
            checks.append(Check("timeline_duration", st, f"planned duration {total:.2f}s (Shorts target 5-60s)", round(total, 3)))
    except Exception as exc:  # probing failure
        checks.append(Check("timeline_duration", "warn", f"could not compute timeline: {exc}"))

    for lg in langs:
        if lg not in m.variants:
            continue
        v = m.variants[lg]
        if not v.subtitles_path and not v.inline_cues:
            checks.append(Check(f"subtitles_{lg}", "warn", f"no {lg} subtitles defined"))
            continue
        if v.subtitles_path and not v.subtitles_path.exists():
            continue
        if v.subtitles_path:
            try:
                read_text_utf8(v.subtitles_path)
                checks.append(Check(f"subtitles_{lg}_encoding", "pass", "UTF-8 encoding OK"))
            except SubtitleError as exc:
                checks.append(Check(f"subtitles_{lg}_encoding", "fail", str(exc)))
                continue
        try:
            cues = load_variant_cues(m, lg)
        except (SubtitleError, ValueError, KeyError) as exc:
            checks.append(Check(f"subtitles_{lg}", "fail", f"could not parse subtitles: {exc}"))
            continue
        issues = validate_cues(cues, lg, total)
        for iss in issues:
            checks.append(Check(f"subtitles_{lg}", iss.level, iss.message, iss.cue))
        if not issues:
            checks.append(Check(f"subtitles_{lg}", "pass", f"{len(cues)} cues valid"))
        if v.voiceover is None:
            checks.append(Check(f"voiceover_{lg}", "warn", f"no {lg} voiceover; output will use music or silence"))
    return _report("preflight", str(manifest_path), checks, {"episode_id": m.episode_id, "languages": langs})


# ------------------------------------------------------------------ post-render helpers
def mp4_top_level_boxes(path: Path | str) -> list[str]:
    boxes = []
    with open(path, "rb") as fh:
        while True:
            hdr = fh.read(8)
            if len(hdr) < 8:
                break
            size, typ = struct.unpack(">I4s", hdr)
            boxes.append(typ.decode("latin-1"))
            if size == 1:
                size = struct.unpack(">Q", fh.read(8))[0]
                fh.seek(size - 16, 1)
            elif size == 0:
                break
            else:
                fh.seek(size - 8, 1)
    return boxes


def _fraction(s: str | None) -> float:
    if not s:
        return 0.0
    if "/" in s:
        a, b = s.split("/")
        return float(a) / float(b) if float(b) else 0.0
    return float(s)


def _ffmpeg_stderr(args: list[str]) -> str:
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", *args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True)
    return proc.stderr


def measure_ebur128(path: Path | str) -> dict:
    err = _ffmpeg_stderr(["-i", str(path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"])
    summary = err[err.rfind("Summary:"):] if "Summary:" in err else err
    out: dict = {}
    m = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", summary)
    if m:
        out["integrated_lufs"] = float(m.group(1))
    m = re.search(r"LRA:\s+(-?[\d.]+) LU", summary)
    if m:
        out["lra"] = float(m.group(1))
    m = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summary)
    if m:
        out["true_peak_dbtp"] = float(m.group(1))
    return out


def detect_silence(path: Path | str, noise_db: float = -45.0, min_d: float = 0.3) -> list[tuple[float, float]]:
    err = _ffmpeg_stderr(["-i", str(path), "-vn", "-af", f"silencedetect=noise={noise_db}dB:d={min_d}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    spans = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else None
        spans.append((max(0.0, s), e))  # e None => until end
    return spans


def mean_volume(path: Path | str) -> float | None:
    err = _ffmpeg_stderr(["-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"])
    m = re.search(r"mean_volume: (-?[\d.]+) dB", err)
    return float(m.group(1)) if m else None


@dataclass
class QAThresholds:
    min_duration: float = 5.0
    max_duration: float = 60.0
    target_lufs: float = -14.0
    lufs_tolerance: float = 1.5
    max_true_peak: float = -1.0
    expected_fps: float = 30.0
    expected_sample_rate: int = 48000
    max_lead_silence: float = 1.0
    max_trail_silence: float = 2.0
    black_min_duration: float = 0.3
    freeze_min_duration: float = 2.0


def post_render(video_path: Path | str, th: QAThresholds | None = None) -> dict:
    th = th or QAThresholds()
    video_path = Path(video_path)
    checks: list[Check] = []
    if not video_path.exists():
        checks.append(Check("file", "fail", f"file not found: {video_path}"))
        return _report("post_render", str(video_path), checks)
    try:
        info = ffprobe_json(video_path)
    except Exception as exc:
        checks.append(Check("probe", "fail", f"ffprobe failed: {exc}"))
        return _report("post_render", str(video_path), checks)
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = info.get("format", {})
    duration = float(fmt.get("duration") or 0.0)
    metrics: dict = {"duration": duration}

    if v is None:
        checks.append(Check("video_stream", "fail", "no video stream"))
    else:
        w, h = int(v.get("width", 0)), int(v.get("height", 0))
        metrics["resolution"] = f"{w}x{h}"
        ok = (w, h) == (WIDTH, HEIGHT)
        checks.append(Check("resolution", "pass" if ok else "fail", f"{w}x{h} (expected {WIDTH}x{HEIGHT})", [w, h]))
        ar_ok = h and abs(w / h - 9 / 16) < 0.005
        checks.append(Check("aspect_ratio", "pass" if ar_ok else "fail", f"{w}:{h} ({'9:16' if ar_ok else 'not 9:16'})"))
        fps = _fraction(v.get("avg_frame_rate")) or _fraction(v.get("r_frame_rate"))
        metrics["fps"] = round(fps, 3)
        checks.append(Check("fps", "pass" if abs(fps - th.expected_fps) < 0.05 else "warn",
                            f"{fps:.3f} fps (expected {th.expected_fps:g})", round(fps, 3)))
        codec = v.get("codec_name")
        metrics["video_codec"] = codec
        checks.append(Check("video_codec", "pass" if codec == "h264" else "fail", f"{codec} (expected h264)"))
        pix = v.get("pix_fmt")
        metrics["pix_fmt"] = pix
        checks.append(Check("pixel_format", "pass" if pix == "yuv420p" else "fail", f"{pix} (expected yuv420p)"))

    st = "pass" if th.min_duration <= duration <= th.max_duration else "fail"
    checks.append(Check("duration", st, f"{duration:.2f}s (allowed {th.min_duration:g}-{th.max_duration:g}s)", round(duration, 3)))

    try:
        boxes = mp4_top_level_boxes(video_path)
        metrics["boxes"] = boxes
        if "moov" in boxes and "mdat" in boxes:
            fast = boxes.index("moov") < boxes.index("mdat")
            checks.append(Check("faststart", "pass" if fast else "fail",
                                "moov atom before mdat (faststart)" if fast else "moov atom after mdat: not stream-optimised"))
        else:
            checks.append(Check("faststart", "warn", f"could not locate moov/mdat boxes: {boxes}"))
    except Exception as exc:
        checks.append(Check("faststart", "warn", f"box scan failed: {exc}"))

    if a is None:
        checks.append(Check("audio_stream", "fail", "no audio stream"))
    else:
        ac = a.get("codec_name")
        metrics["audio_codec"] = ac
        checks.append(Check("audio_codec", "pass" if ac == "aac" else "fail", f"{ac} (expected aac)"))
        sr = int(a.get("sample_rate", 0))
        metrics["sample_rate"] = sr
        checks.append(Check("sample_rate", "pass" if sr == th.expected_sample_rate else "warn",
                            f"{sr} Hz (expected {th.expected_sample_rate})", sr))
        mv = mean_volume(video_path)
        metrics["mean_volume_db"] = mv
        silent = mv is None or mv < -60
        checks.append(Check("audio_not_silent", "fail" if silent else "pass",
                            "audio track is silent" if silent else f"mean volume {mv} dB", mv))
        loud = measure_ebur128(video_path)
        metrics.update(loud)
        li = loud.get("integrated_lufs")
        if li is None or li == float("-inf"):
            checks.append(Check("loudness", "fail", "could not measure integrated loudness", li))
        else:
            diff = abs(li - th.target_lufs)
            st = "pass" if diff <= th.lufs_tolerance else ("warn" if diff <= th.lufs_tolerance * 2 else "fail")
            checks.append(Check("loudness", st, f"integrated {li:.1f} LUFS (target {th.target_lufs:g} ±{th.lufs_tolerance:g})", li))
        tp = loud.get("true_peak_dbtp")
        if tp is not None and tp != float("-inf"):
            checks.append(Check("true_peak", "pass" if tp <= th.max_true_peak else "fail",
                                f"true peak {tp:.1f} dBTP (max {th.max_true_peak:g})", tp))
        spans = detect_silence(video_path)
        metrics["silence_spans"] = spans
        lead = next((e for s, e in spans if s <= 0.05), 0.0) if spans else 0.0
        if spans and spans[0][0] <= 0.05:
            lead = spans[0][1] if spans[0][1] is not None else duration
        else:
            lead = 0.0
        trail = 0.0
        if spans and spans[-1][1] is None:
            trail = duration - spans[-1][0]
        elif spans and spans[-1][1] is not None and spans[-1][1] >= duration - 0.1:
            trail = duration - spans[-1][0]
        metrics["leading_silence"], metrics["trailing_silence"] = round(lead, 3), round(trail, 3)
        checks.append(Check("leading_silence", "pass" if lead <= th.max_lead_silence else "warn",
                            f"leading silence {lead:.2f}s (max {th.max_lead_silence:g}s)", round(lead, 3)))
        checks.append(Check("trailing_silence", "pass" if trail <= th.max_trail_silence else "warn",
                            f"trailing silence {trail:.2f}s (max {th.max_trail_silence:g}s)", round(trail, 3)))

    if v is not None:
        err = _ffmpeg_stderr(["-i", str(video_path), "-vf",
                              f"blackdetect=d={th.black_min_duration}:pic_th=0.98:pix_th=0.10", "-an", "-f", "null", "-"])
        blacks = re.findall(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)", err)
        metrics["black_segments"] = [[float(x) for x in b] for b in blacks]
        checks.append(Check("black_frames", "warn" if blacks else "pass",
                            f"{len(blacks)} black segment(s) >= {th.black_min_duration}s" if blacks else "no black segments",
                            metrics["black_segments"]))
        err = _ffmpeg_stderr(["-i", str(video_path), "-vf",
                              f"freezedetect=n=0.003:d={th.freeze_min_duration}", "-an", "-f", "null", "-"])
        fs = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", err)]
        fe = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", err)]
        freezes = [[s, fe[i] if i < len(fe) else duration] for i, s in enumerate(fs)]
        # The last frame held to the end is sometimes not reported with an end; keep as is.
        metrics["freeze_segments"] = freezes
        checks.append(Check("frozen_frames", "warn" if freezes else "pass",
                            f"{len(freezes)} frozen segment(s) >= {th.freeze_min_duration}s" if freezes
                            else "no frozen segments", freezes))
    return _report("post_render", str(video_path), checks, {"metrics": metrics})


def write_report(report: dict, path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


_ICON = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "info": "INFO"}


def format_report(report: dict, verbose: bool = False) -> str:
    lines = [f"QA {report['kind']}: {report['target']}"]
    for c in report["checks"]:
        if verbose or c["status"] != "pass":
            lines.append(f"  [{_ICON[c['status']]}] {c['name']}: {c['message']}")
    cnt = report["counts"]
    lines.append(f"  => {report['status'].upper()}  (pass {cnt['pass']}, warn {cnt['warn']}, fail {cnt['fail']})")
    return "\n".join(lines)
