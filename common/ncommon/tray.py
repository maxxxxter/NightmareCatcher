"""Tray- und Fenster-Symbol für NightmareCatcher.

Lädt das App-Icon (assets/icon/png/nightmarecatcher-<größe>.png). In der EXE
packt PyInstaller die PNGs nach ``sys._MEIPASS/assets/`` (siehe build_exe.ps1).
Fehlt die Datei oder Pillow kann sie nicht lesen, zeichnet ``make_icon_image``
den alten lila Kreis mit weißem N als Rückfall.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def icon_path(size: int = 64) -> Optional[Path]:
    """Pfad zum PNG-Icon der gewünschten Größe oder None, wenn es fehlt."""
    name = f"nightmarecatcher-{size}.png"
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates += [Path(meipass) / "assets" / name,
                       Path(meipass) / "assets" / "icon" / "png" / name]
    candidates.append(_REPO_ROOT / "assets" / "icon" / "png" / name)
    for p in candidates:
        if p.is_file():
            return p
    return None


def _fallback_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([2, 2, 62, 62], fill=(83, 74, 183, 255))
    d.line([(20, 46), (20, 18)], fill=(255, 255, 255, 255), width=7)
    d.line([(20, 18), (44, 46)], fill=(255, 255, 255, 255), width=7)
    d.line([(44, 46), (44, 18)], fill=(255, 255, 255, 255), width=7)
    return img


def make_icon_image(size: int = 64):
    """PIL-Bild des App-Icons (RGBA); Rückfall: lila Kreis mit N."""
    p = icon_path(size)
    if p is not None:
        try:
            from PIL import Image

            with Image.open(p) as img:
                return img.convert("RGBA")
        except Exception:
            pass
    return _fallback_image()
