"""Farben und Schriften des Agent-Fensters aus den Design-Tokens.

Die Werte sind eine Kopie von server/static/design/tokens.json (Quelle:
udm-wan-speed-monitor 2.0.9). Die EXE braucht so keine Zusatzdatei;
tests/agent/test_theme.py prüft, dass die Kopie mit tokens.json übereinstimmt.
Nach einer Änderung an tokens.json hier dieselben Werte eintragen.
"""
from __future__ import annotations

DEFAULT_THEME = 'unifi'

THEMES: dict = {'unifi': {'label': 'UniFi',
           'colors': {'background': '#0b0f17',
                      'title_bar': '#111826',
                      'card': '#151c28',
                      'graph_bg': '#0f1520',
                      'grid': '#1f2a3a',
                      'border': '#243145',
                      'text': '#e8eef7',
                      'muted': '#7b8aa3',
                      'down': '#4797ff',
                      'up': '#7ad3ff',
                      'ping': '#f5a524',
                      'plan': '#c084fc',
                      'ok': '#34d399',
                      'warning': '#fbbf24',
                      'error': '#f87171',
                      'accent': '#4797ff'},
           'font_family': '"Segoe UI", system-ui, -apple-system, Roboto, sans-serif',
           'font_family_mono': 'ui-monospace, "Cascadia Mono", Consolas, monospace',
           'card_radius_px': 12},
 'hell': {'label': 'Hell',
          'colors': {'background': '#eef1f5',
                     'title_bar': '#ffffff',
                     'card': '#ffffff',
                     'graph_bg': '#f6f8fb',
                     'grid': '#dde3eb',
                     'border': '#d5dce6',
                     'text': '#10161f',
                     'muted': '#5b6878',
                     'down': '#0a7d32',
                     'up': '#0067c5',
                     'ping': '#b45309',
                     'plan': '#9333ea',
                     'ok': '#059669',
                     'warning': '#b45309',
                     'error': '#dc2626',
                     'accent': '#0a7d32'},
          'font_family': '"Segoe UI", system-ui, -apple-system, Roboto, sans-serif',
          'font_family_mono': 'ui-monospace, "Cascadia Mono", Consolas, monospace',
          'card_radius_px': 10},
 'radler': {'label': 'Radler Labs',
            'colors': {'background': '#080f18',
                       'title_bar': '#0e1623',
                       'card': '#0e1623',
                       'graph_bg': '#080f18',
                       'grid': '#232e3f',
                       'border': '#3a4c63',
                       'text': '#eef2f7',
                       'muted': '#8a9aae',
                       'down': '#3c88fd',
                       'up': '#65adff',
                       'ping': '#c8d2de',
                       'plan': '#3a4c63',
                       'ok': '#65adff',
                       'warning': '#e5b552',
                       'error': '#f2766b',
                       'accent': '#3c88fd'},
            'font_family': '"Martian Mono", ui-monospace, "Cascadia Mono", Consolas, monospace',
            'font_family_mono': '"Martian Mono", ui-monospace, "Cascadia Mono", Consolas, monospace',
            'card_radius_px': 0}}

FONT_SIZES_PT: dict = {'base': 10, 'card_title': 11, 'big_number': 26, 'range_button': 9, 'axis': 8}
SPACING_PX: dict = {'window': 8, 'card_gap': 4, 'card_columns': 12, 'card_padding': 12}
BAR: dict = {'height_px': 5, 'warning_from_percent': 70, 'error_from_percent': 90}


def colors(theme: str) -> dict:
    return THEMES.get(theme, THEMES[DEFAULT_THEME])["colors"]


def tk_font_family(theme: str) -> str:
    """Erste Schrift aus der CSS-Liste; Tk weicht selbst aus, wenn sie fehlt
    (Martian Mono ist nicht überall installiert)."""
    fam = THEMES.get(theme, THEMES[DEFAULT_THEME])["font_family"]
    return fam.split(",")[0].strip().strip('"')


def mix(fg: str, bg: str, amount: float) -> str:
    """Mischt fg mit dem Anteil amount (0..1) in bg - für Hover-Flächen
    ('10-12 % text eingemischt' laut Design-Vorgaben)."""
    f = [int(fg[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(bg[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(b[i] + (f[i] - b[i]) * amount):02x}" for i in range(3))
