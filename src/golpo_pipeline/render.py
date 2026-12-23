"""Single-episode, single-language render orchestration."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import PIPELINE_VERSION
from .audio import AudioMixSpec, mix_audio
from .compositor import TimelineEntry, apply_overlays_and_subtitles, concat_scenes, render_scene
from .ffmpeg_utils import require_tools
from .framing import render_safezone_guide
from .manifest import EpisodeManifest, load_manifest, scene_durations
from .subtitles import Cue, SubtitleStyle, load_subtitles, parse_cues_json, subtitle_band, write_ass


class RenderError(RuntimeError):
    pass


@dataclass
class RenderResult:
    episode_id: str
    lang: str
    output: str
    status: str  # rendered | skipped | planned | failed
    duration: float | None = None
    input_hash: str | None = None
    elapsed_s: float | None = None
    font: str | None = None
    timeline: list[dict] = field(default_factory=list)
    audio: dict = field(default_factory=dict)
    error: str | None = None
    workdir: str | None = None

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


def sidecar_path(output: Path) -> Path:
    return output.with_suffix(".render.json")


def compute_input_hash(m: EpisodeManifest, lang: str, extra: dict | None = None) -> str:
    h = hashlib.sha256()
    h.update(PIPELINE_VERSION.encode())
    h.update(json.dumps(m.data, sort_keys=True, ensure_ascii=False).encode())
    h.update(lang.encode())
    h.update(json.dumps(extra or {}, sort_keys=True).encode())
    for label, p in m.referenced_files(lang):
        h.update(label.encode())
        if p.exists():
            st = p.stat()
            h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
            if st.st_size < 50_000_000:
                h.update(p.read_bytes())
        else:
            h.update(b"missing")
    return h.hexdigest()


def is_up_to_date(output: Path, input_hash: str) -> bool:
    sc = sidecar_path(output)
    if not output.exists() or not sc.exists():
        return False
    try:
        return json.loads(sc.read_text()).get("input_hash") == input_hash
    except (json.JSONDecodeError, OSError):
        return False


def load_variant_cues(m: EpisodeManifest, lang: str) -> list[Cue]:
    v = m.variants[lang]
    if v.subtitles_path:
        return load_subtitles(v.subtitles_path)
    if v.inline_cues:
        return parse_cues_json(v.inline_cues)
    return []


def output_path_for(m: EpisodeManifest, lang: str, out_dir: Path) -> Path:
    return Path(out_dir) / f"{m.episode_id}_{lang}.mp4"


def render_episode(manifest: EpisodeManifest | Path | str, lang: str, out_dir: Path | str, *,
                   resume: bool = False, dry_run: bool = False, keep_work: bool = False,
                   safezone_guide: bool = False, log=print) -> RenderResult:
    require_tools()
    m = manifest if isinstance(manifest, EpisodeManifest) else load_manifest(manifest)
    if lang not in m.variants:
        raise RenderError(f"Manifest {m.episode_id} has no '{lang}' variant (has: {sorted(m.variants)})")
    out_dir = Path(out_dir)
    output = output_path_for(m, lang, out_dir)
    extra = {"safezone_guide": safezone_guide}
    ih = compute_input_hash(m, lang, extra)
    if resume and is_up_to_date(output, ih):
        return RenderResult(m.episode_id, lang, str(output), "skipped", input_hash=ih)
    if dry_run:
        return RenderResult(m.episode_id, lang, str(output), "planned", input_hash=ih)

    missing = [f"{label}: {p}" for label, p in m.referenced_files(lang) if not p.exists()]
    if missing:
        raise RenderError("Missing input files: " + "; ".join(missing))

    t0 = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / ".work" / f"{m.episode_id}_{lang}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    durations = scene_durations(m)
    clips = []
    for i, (sc, d) in enumerate(zip(m.scenes, durations)):
        clips.append(render_scene(sc, d, work / f"scene_{i:02d}.mp4", m.fps))
    stitched, timeline, total = concat_scenes(clips, m.scenes, durations, work / "stitched.mp4", m.fps)

    variant = m.variants[lang]
    ass_path = None
    font = None
    cues = load_variant_cues(m, lang)
    style = SubtitleStyle.from_dict(variant.subtitle_style)
    if cues and variant.burn_subtitles:
        ass_path, font = write_ass(cues, lang, work / f"subs_{lang}.ass", style, title=m.episode_id)

    a = m.audio
    mix_spec = AudioMixSpec(
        voiceover=variant.voiceover, music=m.music,
        music_volume_db=float(a.get("music_volume_db", -20.0)),
        voice_volume_db=float(a.get("voice_volume_db", 0.0)),
        ducking=bool(a.get("ducking", True)),
        fade_in=float(a.get("fade_in", 0.5)), fade_out=float(a.get("fade_out", 1.0)),
        loudness_normalize=bool(a.get("loudness_normalize", True)),
        target_lufs=float(a.get("target_lufs", -14.0)), true_peak=float(a.get("true_peak", -1.5)),
    )
    audio_wav = work / "mix.wav"
    audio_info = mix_audio(mix_spec, total, audio_wav, work)

    guide = None
    if safezone_guide:
        guide = render_safezone_guide(work / "safezone.png", subtitle_band=subtitle_band(style, lang))

    tmp_out = work / "final.mp4"
    apply_overlays_and_subtitles(stitched, m.overlays, total, ass_path, tmp_out, work, m.fps, m.crf,
                                 m.preset, audio_wav, guide)
    shutil.move(str(tmp_out), str(output))
    result = RenderResult(
        m.episode_id, lang, str(output), "rendered", duration=round(total, 3), input_hash=ih,
        elapsed_s=round(time.time() - t0, 2), font=font,
        timeline=[t.__dict__ for t in timeline], audio=audio_info,
        workdir=str(work) if keep_work else None,
    )
    sidecar_path(output).write_text(json.dumps({"pipeline_version": PIPELINE_VERSION, "manifest": str(m.path),
                                                **result.to_dict()}, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
    if not keep_work:
        shutil.rmtree(work, ignore_errors=True)
        try:
            (out_dir / ".work").rmdir()
        except OSError:
            pass
    log(f"[{m.episode_id}/{lang}] rendered {output} ({total:.2f}s, {result.elapsed_s}s)")
    return result
