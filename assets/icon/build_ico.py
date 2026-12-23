"""Baut nightmarecatcher.ico aus den gerenderten PNGs (siehe render_png.js).

Jede Größe im ICO kommt aus ihrer eigenen, direkt gerenderten PNG statt
aus einer Verkleinerung, damit 16 und 32 px scharf bleiben.
Nutzung: python assets/icon/build_ico.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def main() -> None:
    images = [Image.open(HERE / "png" / f"nightmarecatcher-{s}.png").convert("RGBA") for s in ICO_SIZES]
    largest = images[-1]
    largest.save(
        HERE / "nightmarecatcher.ico",
        format="ICO",
        sizes=[(s, s) for s in ICO_SIZES],
        append_images=images[:-1],
    )
    print("geschrieben:", HERE / "nightmarecatcher.ico")


if __name__ == "__main__":
    main()
