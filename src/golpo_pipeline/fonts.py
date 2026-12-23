"""Font discovery for Bangla (and English) subtitle rendering.

libass (used by ffmpeg's ass filter) resolves fonts through fontconfig.
On some sandboxed systems Noto Sans Bengali ships on disk but is not registered
with fontconfig; ensure_fonts_registered() copies such stock fonts into the
per-user font directory (~/.local/share/fonts) so libass can find them.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

BANGLA_FONT_PREFERENCES = ("Noto Sans Bengali", "Hind Siliguri", "Noto Serif Bengali", "Mina", "Atma", "Kalpurush")
ENGLISH_FONT_PREFERENCES = ("Montserrat", "Poppins", "Inter", "Noto Sans", "DejaVu Sans", "Liberation Sans")

STOCK_FONT_DIRS = (
    Path("/usr/share/sand-box-stock-fonts"),
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
)


@dataclass
class FontInfo:
    family: str
    path: str
    supports_bangla: bool


def _fc_list(args: list[str]) -> list[str]:
    if shutil.which("fc-list") is None:
        return []
    proc = subprocess.run(["fc-list", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def bangla_fonts() -> list[FontInfo]:
    out = []
    for line in _fc_list([":lang=bn", "file", "family"]):
        if ":" not in line:
            continue
        path, fam = line.split(":", 1)
        out.append(FontInfo(fam.strip().split(",")[0], path.strip(), True))
    return out


def family_available(family: str) -> bool:
    for line in _fc_list([family, "family"]):
        fams = [f.strip().lower() for f in line.split(",")]
        if family.lower() in fams:
            return True
    return False


def family_supports_bangla(family: str) -> bool:
    return any(f.family.lower() == family.lower() for f in bangla_fonts())


def ensure_fonts_registered(verbose: bool = False) -> list[str]:
    """Register stock Bengali fonts with the user fontconfig if none are visible."""
    if bangla_fonts():
        return []
    user_dir = Path.home() / ".local" / "share" / "fonts" / "golpo-boli"
    copied: list[str] = []
    for root in STOCK_FONT_DIRS:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.suffix.lower() in (".ttf", ".otf") and "bengali" in p.name.lower():
                user_dir.mkdir(parents=True, exist_ok=True)
                dst = user_dir / p.name
                if not dst.exists():
                    shutil.copy2(p, dst)
                    copied.append(str(dst))
    if copied and shutil.which("fc-cache"):
        subprocess.run(["fc-cache", "-f", str(user_dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if verbose and copied:
        print(f"Registered {len(copied)} Bengali font file(s) in {user_dir}")
    return copied


def pick_font(lang: str, preferred: str | None = None) -> str:
    """Pick a font family for the language, honouring a preferred family if usable."""
    if lang == "bn":
        ensure_fonts_registered()
        if preferred and family_supports_bangla(preferred):
            return preferred
        for fam in BANGLA_FONT_PREFERENCES:
            if family_supports_bangla(fam):
                return fam
        fonts = bangla_fonts()
        if fonts:
            return fonts[0].family
        raise RuntimeError(
            "No Bangla-capable font found. Install 'fonts-noto-core' (Noto Sans Bengali) "
            "or place a Bengali TTF in ~/.local/share/fonts and run fc-cache."
        )
    if preferred and family_available(preferred):
        return preferred
    for fam in ENGLISH_FONT_PREFERENCES:
        if family_available(fam):
            return fam
    return "Sans"


def font_dirs_for_libass() -> list[str]:
    d = Path.home() / ".local" / "share" / "fonts"
    return [str(d)] if os.path.isdir(d) else []
