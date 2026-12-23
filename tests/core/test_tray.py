"""Tray-Symbol: neues App-Icon aus assets/, alter Kreis als Rückfall."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("PIL")

from ncommon import tray  # noqa: E402


def test_icon_from_assets():
    p = tray.icon_path(64)
    assert p is not None and p.name == "nightmarecatcher-64.png"
    img = tray.make_icon_image()
    assert img.mode == "RGBA" and img.size == (64, 64)


def test_icon_from_meipass(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    src = tray.icon_path(64)
    (tmp_path / "assets" / src.name).write_bytes(src.read_bytes())
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert tray.icon_path(64) == tmp_path / "assets" / src.name


def test_fallback_when_missing(monkeypatch):
    monkeypatch.setattr(tray, "_REPO_ROOT", Path("/nicht/vorhanden"))
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert tray.icon_path(64) is None
    img = tray.make_icon_image()
    assert img.size == (64, 64)
    assert img.getpixel((32, 4))[:3] == (83, 74, 183)
