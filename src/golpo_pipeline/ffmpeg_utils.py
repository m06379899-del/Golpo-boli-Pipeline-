"""Thin wrappers around ffmpeg / ffprobe with clear error messages."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


class FFmpegError(RuntimeError):
    pass


def require_tools() -> None:
    missing = [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
    if missing:
        raise FFmpegError(f"Missing required tool(s): {', '.join(missing)}. Install FFmpeg.")


def run(cmd: list[str], cwd: Path | str | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        [str(c) for c in cmd], cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-25:])
        raise FFmpegError(f"Command failed ({proc.returncode}): {' '.join(map(str, cmd))}\n{tail}")
    return proc


def ffmpeg(args: list, cwd: Path | str | None = None) -> subprocess.CompletedProcess:
    return run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *args], cwd=cwd)


def ffprobe_json(path: Path | str) -> dict:
    proc = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    return json.loads(proc.stdout or "{}")


def media_duration(path: Path | str) -> float:
    info = ffprobe_json(path)
    d = info.get("format", {}).get("duration")
    if d is None:
        for s in info.get("streams", []):
            if s.get("duration"):
                d = s["duration"]
                break
    return float(d) if d is not None else 0.0


def escape_filter_path(path: Path | str) -> str:
    """Escape a path for use inside an ffmpeg filter option value."""
    s = str(path)
    for ch in ("\\", ":", "'", "[", "]", ","):
        s = s.replace(ch, "\\" + ch)
    return s


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".opus"}


def is_image(path: Path | str) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS
