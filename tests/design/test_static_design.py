"""Prüfungen für das Design-System (Paket B2): Tokens, Kontraste, Seitenvertrag, Verweise."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "server" / "static"
TOKENS = json.loads((STATIC / "design" / "tokens.json").read_text(encoding="utf-8"))
CSS = (STATIC / "css" / "tokens.css").read_text(encoding="utf-8")
PAGES = ["overview", "incidents", "devices", "network", "patterns", "settings"]


def _block(theme: str) -> str:
    m = re.search(r'\[data-theme="%s"\]\s*\{([^}]*)\}' % theme, CSS)
    assert m, f"Theme {theme} fehlt in tokens.css"
    return m.group(1)


@pytest.mark.parametrize("theme", ["unifi", "hell", "radler"])
def test_tokens_css_matches_json(theme):
    block = _block(theme)
    for key, value in TOKENS["themes"][theme]["colors"].items():
        var = "--c-" + key.replace("_", "-")
        assert re.search(r"%s:\s*%s;" % (re.escape(var), re.escape(value)), block), f"{theme}: {var} != {value}"
    assert f"--radius-card: {TOKENS['themes'][theme]['card_radius_px']}px;" in block
    assert f"--font-mono: {TOKENS['themes'][theme]['font_family_mono']};" in block


def test_light_scheme_fallback_is_hell():
    m = re.search(r"prefers-color-scheme: light\)\s*\{\s*:root:not\(\[data-theme\]\)\s*\{([^}]*)\}", CSS)
    assert m
    assert "--c-background: #eef1f5;" in m.group(1)


def _lum(hexcolor: str) -> float:
    h = hexcolor.lstrip("#")
    def ch(c):
        c = int(c, 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(h[i:i + 2]) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    la, lb = sorted([_lum(a), _lum(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


# Vorgabe: Text >= 4,5:1, Nebentext und Kurven >= 3:1.
# Ausnahme: „plan“ im Theme Radler Labs (#3a4c63) ist laut Speed-Monitor nur eine gestrichelte Hilfslinie.
@pytest.mark.parametrize("theme", ["unifi", "hell", "radler"])
def test_contrast(theme):
    c = TOKENS["themes"][theme]["colors"]
    for bg in ("card", "graph_bg", "background", "title_bar"):
        assert _contrast(c["text"], c[bg]) >= 4.5, (theme, "text", bg)
        assert _contrast(c["muted"], c[bg]) >= 4.5, (theme, "muted", bg)
    for fg in ("down", "up", "ping", "ok", "warning", "error", "accent", "plan"):
        if theme == "radler" and fg == "plan":
            continue
        for bg in ("card", "graph_bg"):
            assert _contrast(c[fg], c[bg]) >= 3.0, (theme, fg, bg)


def test_index_references_exist():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for ref in re.findall(r'(?:href|src)="(/static/[^"]+)"', html):
        assert (STATIC / ref[len("/static/"):]).is_file(), ref
    assert 'type="module" src="/static/js/app.js"' in html


def test_legacy_views_removed():
    """Alte Übersicht und alte Einstellungsseite sind entfernt, das Menü verweist nicht mehr darauf."""
    assert not (STATIC / "settings.html").exists()
    assert not (STATIC / "legacy.html").exists()
    app_js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "legacy.html" not in app_js and "Alte Einstellungen" not in app_js


def test_settings_redirects_to_new_page(clients):
    remote, _ = clients
    r = remote.get("/settings", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/#/settings"


def test_logo_and_favicon_are_app_icon(clients):
    icon = (STATIC.parents[1] / "assets" / "icon" / "nightmarecatcher.svg").read_bytes()
    assert (STATIC / "design" / "logo.svg").read_bytes() == icon
    png = (STATIC.parents[1] / "assets" / "icon" / "png" / "nightmarecatcher-32.png").read_bytes()
    assert (STATIC / "favicon-32.png").read_bytes() == png
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'rel="icon" href="/static/favicon-32.png"' in html
    remote, _ = clients
    r = remote.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_ui_meta_theme_follows_setting(clients):
    from nc.settings import store
    remote, _ = clients
    assert remote.get("/api/v2/meta/ui").json() == {"theme": "unifi", "explicit": False}
    store.update({"theme": "radler"})
    assert remote.get("/api/v2/meta/ui").json() == {"theme": "radler", "explicit": True}
    store.update({"theme": "unifi"})      # zurück zur Empfehlung → wieder Systemschema
    assert remote.get("/api/v2/meta/ui").json() == {"theme": "unifi", "explicit": False}


@pytest.mark.parametrize("page", PAGES)
def test_page_modules_follow_contract(page):
    src = (STATIC / "js" / "pages" / page / "index.js").read_text(encoding="utf-8")
    assert "export default" in src
    app = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert f"id: '{page}'" in app


def test_components_exported():
    idx = (STATIC / "js" / "components" / "index.js").read_text(encoding="utf-8")
    for name in ["createCard", "createChip", "createMetric", "createChart", "createSparkline", "createHeatmap",
                 "createTable", "createEventList", "createEmpty", "createLights", "createRangeSelect", "createGauge"]:
        assert f"export {{ {name} }}" in idx, name


def test_no_innerhtml_in_shared_code():
    for f in list((STATIC / "js" / "components").glob("*.js")) + list((STATIC / "js" / "core").glob("*.js")) + [STATIC / "js" / "app.js"]:
        assert not re.search(r"\.(innerHTML|outerHTML)\s*\+?=|insertAdjacentHTML", f.read_text(encoding="utf-8")), f.name


def test_relative_imports_resolve():
    for f in (STATIC / "js").rglob("*.js"):
        for imp in re.findall(r"from '(\.{1,2}/[^']+)'", f.read_text(encoding="utf-8")):
            assert (f.parent / imp).resolve().is_file(), f"{f.relative_to(STATIC)} → {imp}"


@pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")
def test_js_syntax(tmp_path):
    for f in list((STATIC / "js").rglob("*.js")) + [STATIC / "dev" / "gallery.js"]:
        tmp = tmp_path / (f.stem + ".mjs")
        tmp.write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        r = subprocess.run(["node", "--check", str(tmp)], capture_output=True, text=True)
        assert r.returncode == 0, f"{f.relative_to(STATIC)}: {r.stderr}"


def test_fixture_files_are_json():
    for f in (STATIC / "dev" / "fixtures").glob("*.json"):
        data = json.loads(f.read_text(encoding="utf-8"))
        assert all(k.startswith("/api/") for k in data), f.name


def test_fallback_categories_cover_backend():
    """format.js kennt alle Kategorien aus ncommon.categories als Rückfall (ohne geladenes /meta/categories)."""
    from ncommon.categories import CATEGORIES
    src = (STATIC / "js" / "core" / "format.js").read_text(encoding="utf-8")
    block = re.search(r"const FALLBACK_CATEGORIES = \{(.*?)\n\};", src, re.S).group(1)
    keys = set(re.findall(r"(\w+):\s*'", block))
    assert set(CATEGORIES) <= keys, set(CATEGORIES) - keys
    for k in ("internet_ping_timeout", "internet_ping_latency", "port_speed", "wifi_signal"):
        assert k in keys


@pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")
def test_core_js_node():
    r = subprocess.run([shutil.which("node"), "--test", str(Path(__file__).with_name("core.test.mjs"))],
                       capture_output=True, text=True, cwd=STATIC.parents[1], check=False)
    assert r.returncode == 0, r.stdout + r.stderr
