"""Episode manifest schema (v1), loading/validation and workspace scaffolding."""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .ffmpeg_utils import is_image, media_duration, IMAGE_EXTS, VIDEO_EXTS, AUDIO_EXTS
from .specs import FPS, FRAMING_MODES, HEIGHT, MOTION_PRESETS, SUPPORTED_LANGS, TRANSITIONS, WIDTH

SCHEMA_VERSION = "1.0"
OVERLAY_TYPES = ("image", "progress_bar")
SUBTITLE_POSITIONS = ("lower", "middle", "upper")
HIGHLIGHT_MODES = ("none", "karaoke")


class ManifestError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def load_manifest_data(path: Path | str) -> dict:
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise ManifestError(["PyYAML is not installed; use JSON manifests or `pip install pyyaml`"]) from exc
        data = yaml.safe_load(text)
    else:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ManifestError([f"{path.name}: invalid JSON ({exc})"]) from exc
    if not isinstance(data, dict):
        raise ManifestError([f"{path.name}: manifest root must be an object"])
    return data


def _num(v, name: str, errors: list[str], minimum: float | None = None, maximum: float | None = None) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        errors.append(f"{name} must be a number")
        return None
    if minimum is not None and v < minimum:
        errors.append(f"{name} must be >= {minimum}")
    if maximum is not None and v > maximum:
        errors.append(f"{name} must be <= {maximum}")
    return float(v)


def validate_manifest_data(data: dict) -> tuple[list[str], list[str]]:
    """Structural validation. Returns (errors, warnings). Does not touch the filesystem."""
    errors: list[str] = []
    warnings: list[str] = []
    ver = str(data.get("schema_version", ""))
    if ver != SCHEMA_VERSION:
        errors.append(f"schema_version must be '{SCHEMA_VERSION}' (got {ver!r})")
    eid = data.get("episode_id")
    if not isinstance(eid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", eid or ""):
        errors.append("episode_id must be a non-empty slug ([A-Za-z0-9._-])")

    out = data.get("output", {})
    if not isinstance(out, dict):
        errors.append("output must be an object")
        out = {}
    if out.get("width", WIDTH) != WIDTH or out.get("height", HEIGHT) != HEIGHT:
        errors.append(f"output resolution must be {WIDTH}x{HEIGHT} (9:16)")
    if out.get("fps", FPS) != FPS:
        warnings.append(f"output.fps {out.get('fps')} differs from the {FPS} fps default")

    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        errors.append("scenes must be a non-empty list")
        scenes = []
    ids = set()
    for i, sc in enumerate(scenes):
        p = f"scenes[{i}]"
        if not isinstance(sc, dict):
            errors.append(f"{p} must be an object")
            continue
        if not sc.get("source") or not isinstance(sc.get("source"), str):
            errors.append(f"{p}.source is required")
        sid = sc.get("id", f"scene{i + 1}")
        if sid in ids:
            errors.append(f"{p}.id '{sid}' is duplicated")
        ids.add(sid)
        if "duration" in sc and sc["duration"] is not None:
            _num(sc["duration"], f"{p}.duration", errors, minimum=0.1)
        fr = sc.get("framing", "cover")
        if isinstance(fr, dict):
            mode = fr.get("mode", "cover")
            fp = fr.get("focal_point", [0.5, 0.5])
            if not (isinstance(fp, list) and len(fp) == 2):
                errors.append(f"{p}.framing.focal_point must be [x, y]")
            else:
                for j, v in enumerate(fp):
                    _num(v, f"{p}.framing.focal_point[{j}]", errors, 0, 1)
        else:
            mode = fr
        if mode not in FRAMING_MODES:
            errors.append(f"{p}.framing mode '{mode}' invalid; choose {list(FRAMING_MODES)}")
        mo = sc.get("motion", "static")
        preset = mo.get("preset", "static") if isinstance(mo, dict) else mo
        if preset not in MOTION_PRESETS:
            errors.append(f"{p}.motion '{preset}' invalid; choose {list(MOTION_PRESETS)}")
        if isinstance(mo, dict) and "amount" in mo:
            _num(mo["amount"], f"{p}.motion.amount", errors, 0, 1)
        tr = sc.get("transition_out")
        if tr is not None:
            ttype = tr.get("type", "cut") if isinstance(tr, dict) else tr
            if ttype not in TRANSITIONS:
                errors.append(f"{p}.transition_out '{ttype}' invalid; choose {list(TRANSITIONS)}")
            if isinstance(tr, dict) and ttype == "crossfade":
                _num(tr.get("duration", 0.5), f"{p}.transition_out.duration", errors, 0.05, 3)
        if "start" in sc:
            _num(sc["start"], f"{p}.start", errors, 0)

    overlays = data.get("overlays", [])
    if not isinstance(overlays, list):
        errors.append("overlays must be a list")
        overlays = []
    for i, ov in enumerate(overlays):
        p = f"overlays[{i}]"
        if not isinstance(ov, dict):
            errors.append(f"{p} must be an object")
            continue
        typ = ov.get("type", "image")
        if typ not in OVERLAY_TYPES:
            errors.append(f"{p}.type '{typ}' invalid; choose {list(OVERLAY_TYPES)}")
        if typ == "image" and not ov.get("source"):
            errors.append(f"{p}.source is required for image overlays")
        for k in ("start", "end"):
            if ov.get(k) is not None:
                _num(ov[k], f"{p}.{k}", errors, 0)
        if ov.get("start") is not None and ov.get("end") is not None and ov["end"] <= ov["start"]:
            errors.append(f"{p}.end must be greater than start")
        pos = ov.get("position")
        if pos is not None and not (isinstance(pos, dict) and "x" in pos and "y" in pos):
            errors.append(p + ".position must be an object with x and y (normalised 0..1)")
        if "opacity" in ov:
            _num(ov["opacity"], f"{p}.opacity", errors, 0, 1)
        if "width" in ov and ov["width"] is not None:
            _num(ov["width"], f"{p}.width", errors, 0.001, 2)

    audio = data.get("audio", {})
    if not isinstance(audio, dict):
        errors.append("audio must be an object")
        audio = {}
    music = audio.get("music")
    if music is not None and not isinstance(music, (str, dict)):
        errors.append("audio.music must be a path or an object")

    variants = data.get("variants")
    if not isinstance(variants, dict) or not variants:
        errors.append("variants must be an object with at least one of: bn, en")
        variants = {}
    for lang, v in variants.items():
        p = f"variants.{lang}"
        if lang not in SUPPORTED_LANGS:
            errors.append(f"{p}: unsupported language (supported: {list(SUPPORTED_LANGS)})")
        if not isinstance(v, dict):
            errors.append(f"{p} must be an object")
            continue
        subs = v.get("subtitles")
        if subs is not None and not isinstance(subs, (str, list, dict)):
            errors.append(f"{p}.subtitles must be a path, a cue list or an object")
        if isinstance(subs, dict):
            st = subs.get("style", {})
            if isinstance(st, dict):
                if st.get("position", "lower") not in SUBTITLE_POSITIONS:
                    errors.append(f"{p}.subtitles.style.position invalid")
                if st.get("highlight", "none") not in HIGHLIGHT_MODES:
                    errors.append(f"{p}.subtitles.style.highlight invalid")
    return errors, warnings


# ------------------------------------------------------------------ typed view
def _resolve(base: Path, p: str | None) -> Path | None:
    if p is None:
        return None
    path = Path(p)
    return path if path.is_absolute() else (base / path).resolve()


@dataclass
class Scene:
    id: str
    source: Path
    duration: float | None
    framing_mode: str
    focal_x: float
    focal_y: float
    motion: str
    motion_amount: float
    transition_type: str
    transition_duration: float
    start: float = 0.0

    @property
    def is_image(self) -> bool:
        return is_image(self.source)


@dataclass
class Overlay:
    id: str
    type: str
    source: Path | None
    start: float | None
    end: float | None
    x: float
    y: float
    anchor: str
    width: float | None
    opacity: float
    fade: float
    color: str
    height_px: int
    raw: dict = field(default_factory=dict)


@dataclass
class Variant:
    lang: str
    voiceover: Path | None
    subtitles_path: Path | None
    inline_cues: list | None
    subtitle_style: dict
    burn_subtitles: bool = True


@dataclass
class EpisodeManifest:
    path: Path
    data: dict
    episode_id: str
    title: dict
    base_dir: Path
    fps: int
    crf: int
    preset: str
    scenes: list[Scene]
    overlays: list[Overlay]
    music: Path | None
    audio: dict
    variants: dict[str, Variant]
    warnings: list[str] = field(default_factory=list)

    def referenced_files(self, lang: str | None = None) -> list[tuple[str, Path]]:
        refs: list[tuple[str, Path]] = [(f"scene:{s.id}", s.source) for s in self.scenes]
        refs += [(f"overlay:{o.id}", o.source) for o in self.overlays if o.source]
        if self.music:
            refs.append(("audio.music", self.music))
        for lg, v in self.variants.items():
            if lang and lg != lang:
                continue
            if v.voiceover:
                refs.append((f"variants.{lg}.voiceover", v.voiceover))
            if v.subtitles_path:
                refs.append((f"variants.{lg}.subtitles", v.subtitles_path))
        return refs


def _parse_scene(i: int, sc: dict, base: Path) -> Scene:
    fr = sc.get("framing", "cover")
    if isinstance(fr, dict):
        mode = fr.get("mode", "cover")
        fp = fr.get("focal_point", [0.5, 0.5])
    else:
        mode, fp = fr, [0.5, 0.5]
    mo = sc.get("motion", "static")
    if isinstance(mo, dict):
        preset, amount = mo.get("preset", "static"), float(mo.get("amount", 0.15))
    else:
        preset, amount = mo, 0.15
    tr = sc.get("transition_out")
    if isinstance(tr, dict):
        ttype, tdur = tr.get("type", "cut"), float(tr.get("duration", 0.5))
    elif isinstance(tr, str):
        ttype, tdur = tr, 0.5
    else:
        ttype, tdur = "cut", 0.0
    if ttype == "cut":
        tdur = 0.0
    return Scene(
        id=str(sc.get("id", f"scene{i + 1}")), source=_resolve(base, sc["source"]),
        duration=float(sc["duration"]) if sc.get("duration") is not None else None,
        framing_mode=mode, focal_x=float(fp[0]), focal_y=float(fp[1]),
        motion=preset, motion_amount=amount, transition_type=ttype, transition_duration=tdur,
        start=float(sc.get("start", 0.0)),
    )


def _parse_overlay(i: int, ov: dict, base: Path) -> Overlay:
    pos = ov.get("position") or {}
    typ = ov.get("type", "image")
    default_anchor = "top_left"
    return Overlay(
        id=str(ov.get("id", f"overlay{i + 1}")), type=typ,
        source=_resolve(base, ov.get("source")) if ov.get("source") else None,
        start=float(ov["start"]) if ov.get("start") is not None else None,
        end=float(ov["end"]) if ov.get("end") is not None else None,
        x=float(pos.get("x", 0.0)), y=float(pos.get("y", 0.0)),
        anchor=str(ov.get("anchor", default_anchor)),
        width=float(ov["width"]) if ov.get("width") is not None else None,
        opacity=float(ov.get("opacity", 1.0)), fade=float(ov.get("fade", 0.0)),
        color=str(ov.get("color", "#FFD23F")), height_px=int(ov.get("height_px", 12)), raw=ov,
    )


def load_manifest(path: Path | str) -> EpisodeManifest:
    path = Path(path).resolve()
    data = load_manifest_data(path)
    errors, warnings = validate_manifest_data(data)
    if errors:
        raise ManifestError(errors)
    base = _resolve(path.parent, data.get("base_dir", "."))
    out = data.get("output", {})
    scenes = [_parse_scene(i, sc, base) for i, sc in enumerate(data["scenes"])]
    overlays = [_parse_overlay(i, ov, base) for i, ov in enumerate(data.get("overlays", []))]
    audio = dict(data.get("audio", {}) or {})
    music = audio.get("music")
    if isinstance(music, dict):
        music_path = _resolve(base, music.get("source"))
        audio = {**music, **{k: v for k, v in audio.items() if k != "music"}}
    else:
        music_path = _resolve(base, music)
    variants: dict[str, Variant] = {}
    for lang, v in data["variants"].items():
        subs = v.get("subtitles")
        spath, inline, style, burn = None, None, {}, True
        if isinstance(subs, str):
            spath = _resolve(base, subs)
        elif isinstance(subs, list):
            inline = subs
        elif isinstance(subs, dict):
            if subs.get("source"):
                spath = _resolve(base, subs["source"])
            if subs.get("cues"):
                inline = subs["cues"]
            style = subs.get("style", {}) or {}
            burn = bool(subs.get("burn", True))
        variants[lang] = Variant(lang, _resolve(base, v.get("voiceover")), spath, inline, style, burn)
    title = data.get("title", {})
    if isinstance(title, str):
        title = {"default": title}
    return EpisodeManifest(
        path=path, data=data, episode_id=data["episode_id"], title=title, base_dir=base,
        fps=int(out.get("fps", FPS)), crf=int(out.get("crf", 19)), preset=str(out.get("preset", "medium")),
        scenes=scenes, overlays=overlays, music=music_path, audio=audio, variants=variants, warnings=warnings,
    )


def scene_durations(m: EpisodeManifest) -> list[float]:
    out = []
    for s in m.scenes:
        if s.duration is not None:
            out.append(float(s.duration))
        elif s.is_image:
            out.append(4.0)
        else:
            out.append(max(0.1, media_duration(s.source) - s.start))
    return out


def timeline_duration(durations: list[float], scenes: list[Scene]) -> float:
    total = sum(durations)
    for i, s in enumerate(scenes[:-1]):
        total -= s.transition_duration if s.transition_type == "crossfade" else 0.0
    return total


# ------------------------------------------------------------------ scaffolding
def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-") or "episode"


def scaffold_from_workspace(workspace: Path | str, out_dir: Path | str, overwrite: bool = False) -> list[dict]:
    """Scan 02-scripts/ and 03-video-clips/ and write draft manifests (one per episode/topic).

    Recognises 03-video-clips/manifest.csv (clip-to-topic mapping) when present; otherwise groups
    clips by filename prefixes such as ``t012`` / ``topic-012`` / ``ep03``. Script files in
    02-scripts/ are attached by matching topic numbers.
    """
    ws = Path(workspace).resolve()
    out_dir = Path(out_dir)
    clips_dir = ws / "03-video-clips"
    scripts_dir = ws / "02-scripts"
    groups: dict[str, dict] = {}

    def group(key: str) -> dict:
        return groups.setdefault(key, {"clips": [], "scripts": [], "audio": [], "title": None})

    csv_path = clips_dir / "manifest.csv"
    mapped: set[Path] = set()
    if csv_path.exists():
        with csv_path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                keys = {k.lower().strip(): (v or "").strip() for k, v in row.items() if k}
                fname = keys.get("file") or keys.get("filename") or keys.get("clip") or keys.get("path") or ""
                topic = keys.get("topic_id") or keys.get("topic") or keys.get("episode") or keys.get("episode_id") or ""
                if not fname:
                    continue
                p = (clips_dir / fname) if not Path(fname).is_absolute() else Path(fname)
                if not topic or topic.upper().startswith("PENDING"):
                    # unmapped clips (topic_id = PENDING_SYNC) become one draft per clip
                    topic = keys.get("clip_id") or Path(fname).stem
                key = _slug(topic)
                g = group(key)
                g["title"] = g["title"] or keys.get("title") or keys.get("english_title") or None
                (g["audio"] if p.suffix.lower() in AUDIO_EXTS else g["clips"]).append(p)
                mapped.add(p.resolve())
    if clips_dir.exists():
        for p in sorted(clips_dir.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in (IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS):
                continue
            if p.resolve() in mapped:
                continue
            m = re.search(r"(?:topic|episode|ep|t)[-_ ]?(\d{1,3})", p.stem, flags=re.I)
            key = f"topic-{int(m.group(1)):03d}" if m else _slug(p.stem)
            g = group(key)
            (g["audio"] if p.suffix.lower() in AUDIO_EXTS else g["clips"]).append(p)
    scripts = sorted(p for p in scripts_dir.glob("*") if p.is_file()) if scripts_dir.exists() else []
    for sp in scripts:
        m = re.search(r"(\d{1,3})", sp.stem)
        if not m:
            continue
        n = int(m.group(1))
        for key in list(groups):
            km = re.search(r"(\d{1,3})", key)
            if km and int(km.group(1)) == n and "master" not in sp.stem:
                groups[key]["scripts"].append(sp)

    results = []
    out_dir.mkdir(parents=True, exist_ok=True)
    for key, g in sorted(groups.items()):
        target = out_dir / f"{key}.json"
        if target.exists() and not overwrite:
            results.append({"episode_id": key, "manifest": str(target), "status": "exists"})
            continue
        scenes = []
        motions = ["zoom_in", "pan_right", "zoom_out", "pan_left"]
        for i, c in enumerate(g["clips"]):
            scene = {"id": c.stem, "source": str(c), "framing": "cover"}
            if c.suffix.lower() in IMAGE_EXTS:
                scene["duration"] = 4.0
                scene["motion"] = motions[i % len(motions)]
            if i < len(g["clips"]) - 1:
                scene["transition_out"] = {"type": "crossfade", "duration": 0.4}
            scenes.append(scene)
        if not scenes:
            continue
        voice = str(g["audio"][0]) if g["audio"] else None
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "episode_id": key,
            "title": {"en": g["title"]} if g["title"] else {},
            "draft": True,
            "sources": {"scripts": [str(s) for s in g["scripts"]]},
            "output": {"width": WIDTH, "height": HEIGHT, "fps": FPS},
            "scenes": scenes,
            "overlays": [],
            "audio": {"music": None, "ducking": True},
            "variants": {
                "bn": {"voiceover": voice, "subtitles": None},
                "en": {"voiceover": None, "subtitles": None},
            },
        }
        target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        results.append({"episode_id": key, "manifest": str(target), "status": "created",
                        "scenes": len(scenes), "scripts": len(g["scripts"])})
    return results
