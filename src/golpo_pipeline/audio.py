"""Audio mixing: voiceover + background music with ducking, fades and EBU R128 loudness."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .ffmpeg_utils import ffmpeg, run
from .specs import AUDIO_SAMPLE_RATE, TARGET_LUFS, TARGET_TRUE_PEAK


@dataclass
class AudioMixSpec:
    voiceover: Path | None = None
    music: Path | None = None
    music_volume_db: float = -20.0
    voice_volume_db: float = 0.0
    ducking: bool = True
    duck_threshold: float = 0.03
    duck_ratio: float = 8.0
    fade_in: float = 0.5
    fade_out: float = 1.0
    loudness_normalize: bool = True
    target_lufs: float = TARGET_LUFS
    true_peak: float = TARGET_TRUE_PEAK


FMT = f"aformat=sample_fmts=fltp:sample_rates={AUDIO_SAMPLE_RATE}:channel_layouts=stereo"


def build_mix_filtergraph(spec: AudioMixSpec, duration: float, voice_idx: int | None, music_idx: int | None,
                         silence_idx: int | None) -> tuple[str, str]:
    """Return (filter_complex, output_label) producing an un-normalised mix of ``duration`` seconds."""
    d = f"{duration:.3f}"
    parts: list[str] = []
    fade_out_start = max(0.0, duration - max(0.0, spec.fade_out))
    if voice_idx is not None:
        parts.append(f"[{voice_idx}:a]{FMT},volume={spec.voice_volume_db}dB,apad,atrim=0:{d},asetpts=PTS-STARTPTS[voice]")
    if music_idx is not None:
        fades = ""
        if spec.fade_in > 0:
            fades += f",afade=t=in:st=0:d={spec.fade_in:.3f}"
        if spec.fade_out > 0:
            fades += f",afade=t=out:st={fade_out_start:.3f}:d={spec.fade_out:.3f}"
        parts.append(
            f"[{music_idx}:a]{FMT},aresample={AUDIO_SAMPLE_RATE},aloop=loop=-1:size={AUDIO_SAMPLE_RATE * 3600},"
            f"atrim=0:{d},asetpts=PTS-STARTPTS,volume={spec.music_volume_db}dB{fades}[music]"
        )
    if voice_idx is not None and music_idx is not None:
        if spec.ducking:
            parts.append("[voice]asplit=2[voice_sc][voice_mix]")
            parts.append(
                f"[music][voice_sc]sidechaincompress=threshold={spec.duck_threshold}:ratio={spec.duck_ratio}:"
                "attack=15:release=350:makeup=1[ducked]"
            )
            parts.append("[ducked][voice_mix]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]")
        else:
            parts.append("[music][voice]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]")
        out = "mix"
    elif voice_idx is not None:
        out = "voice"
    elif music_idx is not None:
        out = "music"
    else:
        parts.append(f"[{silence_idx}:a]{FMT},atrim=0:{d}[mix]")
        out = "mix"
    parts.append(f"[{out}]atrim=0:{d},apad=whole_dur={d}[mixout]")
    return ";".join(parts), "[mixout]"


def measure_loudness(path: Path | str, target_lufs: float = TARGET_LUFS, true_peak: float = TARGET_TRUE_PEAK) -> dict:
    proc = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-vn",
                "-af", f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11:print_format=json", "-f", "null", "-"])
    m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr, flags=re.S)
    if not m:
        raise RuntimeError("Could not measure loudness")
    return json.loads(m[-1])


def mix_audio(spec: AudioMixSpec, duration: float, out_wav: Path | str, workdir: Path | None = None) -> dict:
    """Mix to a 48 kHz stereo WAV of exactly ``duration`` seconds, loudness-normalised."""
    out_wav = Path(out_wav)
    inputs: list[str] = []
    voice_idx = music_idx = silence_idx = None
    if spec.voiceover:
        voice_idx = len(inputs) // 2
        inputs += ["-i", str(spec.voiceover)]
    if spec.music:
        music_idx = len(inputs) // 2
        inputs += ["-i", str(spec.music)]
    if voice_idx is None and music_idx is None:
        silence_idx = 0
        inputs += ["-f", "lavfi", "-i", f"anullsrc=r={AUDIO_SAMPLE_RATE}:cl=stereo"]
    graph, label = build_mix_filtergraph(spec, duration, voice_idx, music_idx, silence_idx)
    premix = out_wav.with_suffix(".premix.wav")
    ffmpeg([*inputs, "-filter_complex", graph, "-map", label, "-c:a", "pcm_s24le", "-ar", str(AUDIO_SAMPLE_RATE), str(premix)])

    info: dict = {"has_voiceover": spec.voiceover is not None, "has_music": spec.music is not None,
                  "ducking": bool(spec.ducking and spec.voiceover and spec.music)}
    has_signal = spec.voiceover is not None or spec.music is not None
    if spec.loudness_normalize and has_signal:
        meas = measure_loudness(premix, spec.target_lufs, spec.true_peak)
        info["premix_lufs"] = meas.get("input_i")
        if meas.get("input_i") in ("-inf", "inf") or float(meas.get("input_i", -99)) < -70:
            premix.replace(out_wav)
            info["loudnorm"] = "skipped (silent)"
        else:
            ln = (f"loudnorm=I={spec.target_lufs}:TP={spec.true_peak}:LRA=11:measured_I={meas['input_i']}:"
                  f"measured_TP={meas['input_tp']}:measured_LRA={meas['input_lra']}:measured_thresh={meas['input_thresh']}:"
                  f"offset={meas['target_offset']}:linear=true:print_format=summary")
            # linear loudnorm can overshoot true-peak on transients; a limiter guarantees the ceiling
            limit = 10 ** (spec.true_peak / 20)
            ffmpeg(["-i", str(premix), "-af",
                    f"{ln},aresample={AUDIO_SAMPLE_RATE},alimiter=limit={limit:.4f}:attack=5:release=50:level=false:asc=1",
                    "-c:a", "pcm_s24le", "-ar", str(AUDIO_SAMPLE_RATE), str(out_wav)])
            info["loudnorm"] = "two-pass linear + limiter"
        premix.unlink(missing_ok=True)
    else:
        premix.replace(out_wav)
        info["loudnorm"] = "disabled"
    return info
