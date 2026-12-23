"""Scene rendering (framing + motion), transitions, overlays and subtitle burn-in."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageColor

from .ffmpeg_utils import escape_filter_path, ffmpeg
from .framing import SUPERSAMPLE, FramingSpec, MotionSpec, framing_filtergraph, ken_burns_filter
from .manifest import EpisodeManifest, Overlay, Scene, scene_durations
from .specs import FPS, HEIGHT, PIX_FMT, WIDTH


@dataclass
class TimelineEntry:
    scene_id: str
    start: float
    end: float


def render_scene(scene: Scene, duration: float, out_path: Path, fps: int = FPS, crf: int = 16) -> Path:
    """Render one scene to a normalised 1080x1920 yuv420p clip of exactly ``duration`` seconds."""
    frames = max(1, int(round(duration * fps)))
    framing = FramingSpec(scene.framing_mode, scene.focal_x, scene.focal_y)
    motion = MotionSpec(scene.motion, scene.motion_amount, scene.focal_x, scene.focal_y)
    inputs: list[str] = []
    if scene.is_image:
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{1 / fps:.4f}", "-i", str(scene.source)]
    else:
        inputs += ["-stream_loop", "-1", "-ss", f"{scene.start:.3f}", "-i", str(scene.source)]
    graph = framing_filtergraph("0:v", "framed", framing, SUPERSAMPLE, fps)
    kb = ken_burns_filter(frames, motion, fps)
    if not scene.is_image:
        # video: apply motion progressively per frame (zoompan d=1 keeps one output per input frame)
        kb = kb.replace(f":d={frames}:", ":d=1:", 1)
    graph += f";[framed]{kb}[vout]"
    ffmpeg([*inputs, "-filter_complex", graph, "-map", "[vout]", "-frames:v", str(frames), "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", PIX_FMT,
            "-r", str(fps), str(out_path)])
    return out_path


def concat_scenes(clips: list[Path], scenes: list[Scene], durations: list[float], out_path: Path,
                  fps: int = FPS) -> tuple[Path, list[TimelineEntry], float]:
    """Join scene clips with cut / crossfade transitions. Returns (path, timeline, total_duration)."""
    inputs: list[str] = []
    for c in clips:
        inputs += ["-i", str(c)]
    parts = [f"[{i}:v]settb=AVTB,fps={fps},format=yuv420p,setsar=1[s{i}]" for i in range(len(clips))]
    timeline: list[TimelineEntry] = []
    cur = "s0"
    t = durations[0]
    timeline.append(TimelineEntry(scenes[0].id, 0.0, durations[0]))
    for i in range(1, len(clips)):
        prev = scenes[i - 1]
        xf = prev.transition_duration if prev.transition_type == "crossfade" else 0.0
        xf = min(xf, durations[i - 1] / 2, durations[i] / 2) if xf > 0 else 0.0
        out = f"c{i}"
        if xf > 0:
            offset = t - xf
            parts.append(f"[{cur}][s{i}]xfade=transition=fade:duration={xf:.3f}:offset={offset:.3f}[{out}]")
            start = offset
            t = offset + durations[i]
        else:
            parts.append(f"[{cur}][s{i}]concat=n=2:v=1:a=0[{out}]")
            start = t
            t = t + durations[i]
        timeline.append(TimelineEntry(scenes[i].id, start, t))
        cur = out
    parts.append(f"[{cur}]fps={fps},format=yuv420p[vout]")
    ffmpeg([*inputs, "-filter_complex", ";".join(parts), "-map", "[vout]", "-an", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "16", "-pix_fmt", PIX_FMT, str(out_path)])
    return out_path, timeline, t


ANCHORS = {
    "top_left": (0.0, 0.0), "top_center": (0.5, 0.0), "top_right": (1.0, 0.0),
    "center_left": (0.0, 0.5), "center": (0.5, 0.5), "center_right": (1.0, 0.5),
    "bottom_left": (0.0, 1.0), "bottom_center": (0.5, 1.0), "bottom_right": (1.0, 1.0),
}


def _hex_ffmpeg(color: str) -> str:
    r, g, b = ImageColor.getrgb(color)[:3]
    return f"0x{r:02X}{g:02X}{b:02X}"


def make_progress_bar_png(path: Path, width: int, height: int, color: str, track_alpha: int = 70) -> Path:
    img = Image.new("RGBA", (width, height), (255, 255, 255, track_alpha))
    img.paste(Image.new("RGBA", (width, height), ImageColor.getrgb(color)[:3] + (255,)), (0, 0))
    img.save(path)
    return path


def overlay_position(ov: Overlay) -> tuple[str, str]:
    ax, ay = ANCHORS.get(ov.anchor, (0.0, 0.0))
    x = f"(W*{ov.x:.4f}-w*{ax:.2f})"
    y = f"(H*{ov.y:.4f}-h*{ay:.2f})"
    return x, y


def apply_overlays_and_subtitles(video: Path, overlays: list[Overlay], total: float, ass_path: Path | None,
                                out_path: Path, workdir: Path, fps: int = FPS, crf: int = 19,
                                preset: str = "medium", audio: Path | None = None,
                                safezone_guide: Path | None = None) -> Path:
    """Overlay timed assets, burn ASS subtitles and (optionally) mux audio into the final MP4."""
    inputs: list[str] = ["-i", str(video)]
    parts: list[str] = ["[0:v]format=rgba[base0]"]
    cur = "base0"
    idx = 1
    for n, ov in enumerate(overlays):
        start = ov.start if ov.start is not None else 0.0
        end = ov.end if ov.end is not None else total
        nxt = f"base{n + 1}"
        if ov.type == "progress_bar":
            h = max(2, int(ov.height_px))
            w = int(round(WIDTH * (ov.width if ov.width else 1.0)))
            png = make_progress_bar_png(workdir / f"progress_{n}.png", w, h, ov.color)
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(png)]
            # track
            parts.append(f"[{cur}]drawbox=x={int((WIDTH - w) / 2)}:y={int(round(HEIGHT * ov.y))}:w={w}:h={h}:color=white@0.25:t=fill:"
                         f"enable='between(t,{start:.3f},{end:.3f})'[trk{n}]")
            parts.append(f"[{idx}:v]format=rgba,colorchannelmixer=aa={ov.opacity:.3f}[pb{n}]")
            # reveal left-to-right by sliding the bar in from the left
            x_expr = f"{(WIDTH - w) / 2:.1f}-overlay_w*(1-min(max((t-{start:.3f})/{max(0.001, end - start):.3f},0),1))"
            parts.append(f"[trk{n}][pb{n}]overlay=x='{x_expr}':y={int(round(HEIGHT * ov.y))}:"
                         f"enable='between(t,{start:.3f},{end:.3f})':shortest=1[{nxt}]")
        else:
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(ov.source)]
            chain = [f"[{idx}:v]format=rgba"]
            if ov.width:
                chain.append(f"scale={int(round(WIDTH * ov.width))}:-2:flags=lanczos")
            if ov.opacity < 1.0:
                chain.append(f"colorchannelmixer=aa={ov.opacity:.3f}")
            if ov.fade > 0:
                chain.append(f"fade=t=in:st={start:.3f}:d={ov.fade:.3f}:alpha=1")
                chain.append(f"fade=t=out:st={max(start, end - ov.fade):.3f}:d={ov.fade:.3f}:alpha=1")
            parts.append(",".join(chain) + f"[ov{n}]")
            x, y = overlay_position(ov)
            parts.append(f"[{cur}][ov{n}]overlay=x='{x}':y='{y}':enable='between(t,{start:.3f},{end:.3f})':"
                         f"eof_action=repeat:shortest=1[{nxt}]")
        idx += 1
        cur = nxt
    if safezone_guide is not None:
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(safezone_guide)]
        parts.append(f"[{idx}:v]format=rgba[szg]")
        parts.append(f"[{cur}][szg]overlay=0:0:shortest=1[szout]")
        cur = "szout"
        idx += 1
    if ass_path is not None:
        parts.append(f"[{cur}]ass=filename='{escape_filter_path(ass_path)}'[subbed]")
        cur = "subbed"
    parts.append(f"[{cur}]format={PIX_FMT}[vout]")

    audio_args: list[str] = []
    maps = ["-map", "[vout]"]
    if audio is not None:
        audio_args = ["-i", str(audio)]
        maps += ["-map", f"{idx}:a", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    ffmpeg([*inputs, *audio_args, "-filter_complex", ";".join(parts), *maps, "-t", f"{total:.3f}",
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-profile:v", "high", "-pix_fmt", PIX_FMT,
            "-r", str(fps), "-movflags", "+faststart", str(out_path)])
    return out_path
