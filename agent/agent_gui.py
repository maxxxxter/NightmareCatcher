"""NightmareCatcher Agent 2.0 - Fenster mit Statusanzeige.

Optik nach den Design-Vorgaben (Speed-Monitor-Stil, Werte aus theme.py =
server/static/design/tokens.json): schmale Titelleiste mit Menü, App-Name und
Status-Chip, darunter flache Karten für Verbindung (WLAN-Telemetrie), Server,
Messziele und Aufträge/Traceroute, Aktionsleiste, Protokoll und Statuszeile.

Alle Einstellungen werden über "Einstellungen" gepflegt und in agent.db neben
dem Programm gespeichert (eine alte config.yaml wird beim ersten Start
importiert).

Kopplung (2.1, P13): "Mit Server koppeln" sucht den Heimnetz-Server per mDNS
(oder nimmt die eingegebene Adresse) und löst den 6-stelligen Code vom Server
ein. Ein gekoppelter Agent zeigt in den Einstellungen nur noch Gerätename,
Etage, Etagen-Switch und Farbschema; Takt, Ziele und Schwellen gibt der Server
vor. Beim ersten Start ohne Server öffnet sich die Kopplung von selbst.

Nutzung:
    python agent_gui.py
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from typing import Optional

import httpx

import agent_settings
import pairing
import status_view
import theme
from agent import CLOSE_WAIT_S, OUTBOX_PATH, AgentCore, build_targets
from ncommon import autostart
from ncommon.measure import device_id as device_id_mod
from ncommon.version import APP_VERSION
from outbox import Outbox

APP_TITLE = "NightmareCatcher Agent"
AUTOSTART_NAME = "NightmareCatcher-Agent"
_STOPPED = "\x00stopped"


class Palette:
    """Token-Farben und Schriften des gewählten Themes."""

    def __init__(self, name: str) -> None:
        self.name = name if name in theme.THEMES else theme.DEFAULT_THEME
        self.c = theme.colors(self.name)
        fam = theme.tk_font_family(self.name)
        fs = theme.FONT_SIZES_PT
        self.font = (fam, fs["base"])
        self.font_small = (fam, fs["range_button"])
        self.font_title = (fam, fs["card_title"], "bold")
        self.font_app = (fam, fs["card_title"] + 1, "bold")
        self.font_big = (fam, 16, "bold")
        self.hover = theme.mix(self.c["text"], self.c["card"], 0.11)
        self.hover_bar = theme.mix(self.c["text"], self.c["title_bar"], 0.11)

    def level(self, level: str) -> str:
        return self.c[status_view.color_key(level)]

    def chip_bg(self, level: str) -> str:
        return theme.mix(self.level(level), self.c["title_bar"], 0.16)


def apply_ttk_theme(root: tk.Tk, p: Palette) -> None:
    c = p.c
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=c["background"])
    style.configure(".", background=c["card"], foreground=c["text"], fieldbackground=c["graph_bg"],
                    bordercolor=c["border"], lightcolor=c["card"], darkcolor=c["card"],
                    focuscolor=c["accent"], font=p.font)
    style.configure("TFrame", background=c["card"])
    style.configure("TLabel", background=c["card"], foreground=c["text"])
    style.configure("TEntry", fieldbackground=c["graph_bg"], foreground=c["text"], insertcolor=c["text"])
    style.configure("TSpinbox", fieldbackground=c["graph_bg"], foreground=c["text"], insertcolor=c["text"],
                    arrowcolor=c["text"], background=c["card"])
    style.configure("TCombobox", fieldbackground=c["graph_bg"], foreground=c["text"], background=c["card"],
                    arrowcolor=c["text"])
    style.map("TCombobox", fieldbackground=[("readonly", c["graph_bg"])], foreground=[("readonly", c["text"])])
    style.configure("TCheckbutton", background=c["card"], foreground=c["text"])
    style.map("TCheckbutton", background=[("active", c["card"])])
    style.configure("Vertical.TScrollbar", background=c["card"], troughcolor=c["graph_bg"],
                    arrowcolor=c["muted"], bordercolor=c["border"])
    root.option_add("*TCombobox*Listbox*Background", c["card"])
    root.option_add("*TCombobox*Listbox*Foreground", c["text"])
    root.option_add("*TCombobox*Listbox*selectBackground", c["accent"])


# --------------------------------------------------------------------------- Bausteine

def flat_button(parent: tk.Widget, p: Palette, text: str, command, primary: bool = False,
                bg_key: str = "card") -> tk.Label:
    """Flacher Textknopf ohne Rahmen, Hover mit 11 % Text eingemischt."""
    bg = p.c["accent"] if primary else p.c[bg_key]
    fg = p.c["background"] if primary else p.c["text"]
    hover = theme.mix(p.c["text"], bg, 0.15) if primary else theme.mix(p.c["text"], bg, 0.11)
    btn = tk.Label(parent, text=text, bg=bg, fg=fg, font=p.font, padx=12, pady=5, cursor="hand2",
                   takefocus=1)
    btn.bind("<Enter>", lambda e: btn.config(bg=hover))
    btn.bind("<Leave>", lambda e: btn.config(bg=bg))
    btn.bind("<Button-1>", lambda e: command())
    btn.bind("<Return>", lambda e: command())
    btn.bind("<space>", lambda e: command())
    btn.bind("<FocusIn>", lambda e: btn.config(highlightthickness=1, highlightbackground=p.c["accent"]))
    btn.bind("<FocusOut>", lambda e: btn.config(highlightthickness=0))
    return btn


class Bar(tk.Canvas):
    """5-px-Balken wie in den Speed-Monitor-Karten."""

    def __init__(self, parent: tk.Widget, p: Palette, width: int = 220) -> None:
        height = theme.BAR["height_px"]
        super().__init__(parent, width=width, height=height, bg=p.c["card"], highlightthickness=0, bd=0)
        self.p = p
        self._bar_w = width
        self._bar_h = height
        self._last: tuple = (None, "muted")
        self.bind("<Configure>", lambda e: self.set(*self._last))

    def set(self, percent: Optional[float], level: str) -> None:
        self._last = (percent, level)
        self.delete("all")
        w = max(int(self.winfo_width()), 2) if self.winfo_ismapped() else self._bar_w
        self.create_rectangle(0, 0, w, self._bar_h, fill=self.p.c["border"], width=0)
        if percent is not None:
            fill_w = int(w * max(0.0, min(100.0, percent)) / 100)
            if fill_w > 0:
                self.create_rectangle(0, 0, fill_w, self._bar_h, fill=self.p.level(level), width=0)


class Card(tk.Frame):
    """Flache Karte: Kopfzeile (fetter Name, Nebeninfo, Chip rechts) + Inhalt."""

    def __init__(self, parent: tk.Widget, p: Palette, title: str) -> None:
        super().__init__(parent, bg=p.c["card"], highlightthickness=1, highlightbackground=p.c["border"])
        self.p = p
        pad = theme.SPACING_PX["card_padding"]
        head = tk.Frame(self, bg=p.c["card"])
        head.pack(fill="x", padx=pad, pady=(pad - 2, 4))
        self.title = tk.Label(head, text=title, bg=p.c["card"], fg=p.c["text"], font=p.font_title)
        self.title.pack(side="left")
        self.sub = tk.Label(head, text="", bg=p.c["card"], fg=p.c["muted"], font=p.font_small)
        self.sub.pack(side="left", padx=(8, 0))
        self.chip = tk.Label(head, text="", bg=p.c["card"], fg=p.c["muted"], font=p.font_small, padx=8, pady=1)
        self.chip.pack(side="right")
        self.body = tk.Frame(self, bg=p.c["card"])
        self.body.pack(fill="both", expand=True, padx=pad, pady=(0, pad))

    def set_chip(self, text: str, level: str) -> None:
        if not text:
            self.chip.config(text="", bg=self.p.c["card"])
            return
        self.chip.config(text=text, fg=self.p.level(level),
                         bg=theme.mix(self.p.level(level), self.p.c["card"], 0.16))


class KeyValueRows:
    """Zeilen 'Beschriftung  Wert' in einer Karte, Wert farbig nach Stufe."""

    def __init__(self, parent: tk.Widget, p: Palette, wrap: int = 240) -> None:
        self.p = p
        self.wrap = wrap
        self.frame = tk.Frame(parent, bg=p.c["card"])
        self.frame.pack(fill="x")
        self.frame.columnconfigure(1, weight=1)
        self._rows: list[tuple[tk.Label, tk.Label]] = []

    def set(self, rows: list[tuple[str, str, str]]) -> None:
        while len(self._rows) < len(rows):
            i = len(self._rows)
            k = tk.Label(self.frame, bg=self.p.c["card"], fg=self.p.c["muted"], font=self.p.font_small, anchor="w")
            v = tk.Label(self.frame, bg=self.p.c["card"], fg=self.p.c["text"], font=self.p.font, anchor="w",
                         justify="left", wraplength=self.wrap)
            k.grid(row=i, column=0, sticky="nw", padx=(0, 12), pady=1)
            v.grid(row=i, column=1, sticky="w", pady=1)
            self._rows.append((k, v))
        for i, (k, v) in enumerate(self._rows):
            if i < len(rows):
                label, value, level = rows[i]
                k.config(text=label)
                v.config(text=value, fg=self.p.c["text"] if level == "muted" else self.p.level(level))
                k.grid()
                v.grid()
            else:
                k.grid_remove()
                v.grid_remove()


# --------------------------------------------------------------------------- Einstellungen

class SettingsDialog(tk.Toplevel):
    """Einstellungen, gruppiert, mit 'Empfohlen: X' unter jedem Feld.
    Leere Felder überschreiben keine Voreinstellungen; ein leeres Token-Feld
    behält das gespeicherte Token."""

    def __init__(self, parent: tk.Tk, p: Palette, on_saved, on_pair=None, on_unpair=None) -> None:
        super().__init__(parent)
        self.p = p
        self.title("Einstellungen")
        self.configure(bg=p.c["background"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_saved = on_saved

        s = agent_settings.load()
        self.paired = agent_settings.is_paired(s)
        self.token_was_set = bool(s.get("agent_token"))
        self.vars = {
            "device_name": tk.StringVar(value=s["device_name"]),
            "floor": tk.StringVar(value=s["floor"]),
            "server_url": tk.StringVar(value=s["server_url"]),
            "agent_token": tk.StringVar(value=""),
            "report_interval_seconds": tk.StringVar(value=str(s["report_interval_seconds"])),
            "ping_count": tk.StringVar(value=str(s["ping_count"])),
            "gateway": tk.StringVar(value=s["gateway"]),
            "floor_switch": tk.StringVar(value=s["floor_switch"]),
            "internet": tk.StringVar(value=s["internet"]),
            "loss_percent_trigger": tk.StringVar(value=str(s["loss_percent_trigger"])),
            "jitter_ms_trigger": tk.StringVar(value=str(s["jitter_ms_trigger"])),
            "traceroute_on_anomaly": tk.BooleanVar(value=s["traceroute_on_anomaly"]),
            "theme": tk.StringVar(value=theme.THEMES[s["theme"]]["label"]),
        }
        self.clear_token = tk.BooleanVar(value=False)
        self.on_pair = on_pair
        self.on_unpair = on_unpair
        gap = theme.SPACING_PX["card_gap"]
        win = theme.SPACING_PX["window"]

        device = self._card("Gerät und Server", (win, gap))
        self._field(device, "Gerätename", ttk.Entry(device, textvariable=self.vars["device_name"], width=34), "device_name")
        self._field(device, "Stockwerk", ttk.Combobox(device, textvariable=self.vars["floor"], values=agent_settings.FLOORS, state="readonly", width=32), "floor")
        pair_row = tk.Frame(device, bg=p.c["card"])
        pair_row.pack(fill="x", pady=(8, 0))
        if self.paired:
            info = s["pairing"] or {}
            tk.Label(device, text=f"Gekoppelt mit {info.get('server_name') or 'Server'} ({s['server_url']}). "
                                  "Messtakt, Ziele und Schwellen gibt der Server vor.",
                     bg=p.c["card"], fg=p.c["muted"], font=p.font_small, wraplength=460, justify="left",
                     anchor="w").pack(anchor="w", pady=(6, 0), before=pair_row)
            flat_button(pair_row, p, "Neu koppeln …", self._pair, bg_key="card").pack(side="left")
            flat_button(pair_row, p, "Kopplung lösen", self._unpair, bg_key="card").pack(side="left", padx=8)
        else:
            flat_button(pair_row, p, "Mit Server koppeln …", self._pair, primary=True, bg_key="card").pack(side="left")
            tk.Label(pair_row, text="empfohlen: Code vom Server eingeben", bg=p.c["card"], fg=p.c["muted"],
                     font=p.font_small).pack(side="left", padx=8)
            tk.Label(device, text="Ohne Kopplung (ältere Server): Adresse und Token von Hand",
                     bg=p.c["card"], fg=p.c["muted"], font=p.font_small, anchor="w").pack(anchor="w", pady=(10, 0))
            self._field(device, "Server-URL", ttk.Entry(device, textvariable=self.vars["server_url"], width=34), "server_url")
            hint = "gesetzt - leer lassen zum Behalten" if self.token_was_set else "nur nötig, wenn der Server eines verlangt"
            self._field(device, "Agent-Token", ttk.Entry(device, textvariable=self.vars["agent_token"], width=34, show="•"), None, hint)
            if self.token_was_set:
                ttk.Checkbutton(device, text="Gespeichertes Token entfernen", variable=self.clear_token).pack(anchor="w", pady=(2, 0))
            self._field(device, "Meldeintervall (s)", ttk.Spinbox(device, from_=5, to=300, textvariable=self.vars["report_interval_seconds"], width=32), "report_interval_seconds")
            self._field(device, "Pings je Messung", ttk.Spinbox(device, from_=3, to=30, textvariable=self.vars["ping_count"], width=32), "ping_count")

        targets = self._card("Messziele", (0, gap))
        if not self.paired:
            self._field(targets, "Gateway-IP (Router)", ttk.Entry(targets, textvariable=self.vars["gateway"], width=34), "gateway")
        self._field(targets, "Etagen-Switch-IP (optional)", ttk.Entry(targets, textvariable=self.vars["floor_switch"], width=34), "floor_switch")
        if not self.paired:
            self._field(targets, "Internet-Ziele (Komma-getrennt)", ttk.Entry(targets, textvariable=self.vars["internet"], width=34), "internet")

            anomaly = self._card("Auffälligkeiten", (0, gap))
            self._field(anomaly, "Paketverlust-Schwelle (%)", ttk.Spinbox(anomaly, from_=0.5, to=50, increment=0.5, textvariable=self.vars["loss_percent_trigger"], width=32), "loss_percent_trigger")
            self._field(anomaly, "Jitter-Schwelle (ms)", ttk.Spinbox(anomaly, from_=1, to=200, textvariable=self.vars["jitter_ms_trigger"], width=32), "jitter_ms_trigger")
            ttk.Checkbutton(anomaly, text="Bei Auffälligkeit zu Internet-Zielen automatisch Traceroute senden",
                            variable=self.vars["traceroute_on_anomaly"]).pack(anchor="w", pady=(4, 0))

        look = self._card("Darstellung", (0, gap))
        labels = [theme.THEMES[t]["label"] for t in agent_settings.THEMES]
        self._field(look, "Farbschema", ttk.Combobox(look, textvariable=self.vars["theme"], values=labels, state="readonly", width=32), None,
                    f"Empfohlen: {theme.THEMES[agent_settings.DEFAULTS['theme']]['label']}")

        buttons = tk.Frame(self, bg=p.c["background"])
        buttons.pack(fill="x", padx=win, pady=(4, win))
        flat_button(buttons, p, "Speichern", self._save, primary=True, bg_key="background").pack(side="left")
        flat_button(buttons, p, "Abbrechen", self.destroy, bg_key="background").pack(side="left", padx=8)

    def _pair(self) -> None:
        self.destroy()
        if self.on_pair:
            self.on_pair()

    def _unpair(self) -> None:
        if not messagebox.askyesno("Kopplung lösen", "Kopplung mit dem Server lösen? Der Agent meldet dann "
                                   "nichts mehr, bis er neu gekoppelt ist.", parent=self):
            return
        self.destroy()
        if self.on_unpair:
            self.on_unpair()

    def _card(self, title: str, pady) -> tk.Frame:
        card = Card(self, self.p, title)
        card.pack(fill="x", padx=theme.SPACING_PX["window"], pady=pady)
        return card.body

    def _field(self, parent: tk.Frame, label: str, widget: tk.Widget, key: Optional[str], hint: str = "") -> None:
        row = tk.Frame(parent, bg=self.p.c["card"])
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=label, width=28, anchor="w", bg=self.p.c["card"], fg=self.p.c["text"],
                 font=self.p.font).pack(side="left", anchor="n")
        col = tk.Frame(row, bg=self.p.c["card"])
        col.pack(side="left", fill="x", expand=True)
        widget.pack(in_=col, fill="x")
        rec = agent_settings.DEFAULTS.get(key) if key else None
        text = hint or (f"Empfohlen: {rec}" if rec not in (None, "") else "")
        if text:
            tk.Label(col, text=text, bg=self.p.c["card"], fg=self.p.c["muted"], font=self.p.font_small,
                     anchor="w").pack(anchor="w")

    @staticmethod
    def _num(raw: str, cast):
        try:
            return cast(str(raw).strip().replace(",", "."))
        except (TypeError, ValueError):
            return None  # ungültig -> gespeicherten Wert nicht anfassen

    def _save(self) -> None:
        label_to_theme = {theme.THEMES[t]["label"]: t for t in agent_settings.THEMES}
        values = {
            "device_name": self.vars["device_name"].get().strip(),
            "floor": self.vars["floor"].get().strip(),
            "floor_switch": self.vars["floor_switch"].get().strip(),
            "theme": label_to_theme.get(self.vars["theme"].get(), agent_settings.DEFAULTS["theme"]),
        }
        if not self.paired:
            values.update({
                "server_url": self.vars["server_url"].get().strip(),
                "agent_token": self.vars["agent_token"].get().strip(),
                "report_interval_seconds": self._num(self.vars["report_interval_seconds"].get(), int),
                "ping_count": self._num(self.vars["ping_count"].get(), int),
                "gateway": self.vars["gateway"].get().strip(),
                "internet": self.vars["internet"].get().strip(),
                "loss_percent_trigger": self._num(self.vars["loss_percent_trigger"].get(), float),
                "jitter_ms_trigger": self._num(self.vars["jitter_ms_trigger"].get(), float),
                "traceroute_on_anomaly": bool(self.vars["traceroute_on_anomaly"].get()),
            })
        agent_settings.save(values)
        if self.clear_token.get():
            agent_settings.clear_token()
        self.on_saved()
        self.destroy()


# --------------------------------------------------------------------------- Kopplung

class PairDialog(tk.Toplevel):
    """Mit dem Heimnetz-Server koppeln: Server per mDNS finden oder Adresse eingeben,
    6-stelligen Code vom Server eintragen. Netzwerkarbeit läuft in einem Thread;
    das Fenster fragt das Ergebnis alle 100 ms ab (Tk ist nicht threadsicher)."""

    def __init__(self, parent: tk.Tk, p: Palette, on_paired) -> None:
        super().__init__(parent)
        self.p = p
        self.on_paired = on_paired
        self.title("Mit Server koppeln")
        self.configure(bg=p.c["background"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self._found: list[dict] = []
        self._result: "queue.Queue[tuple]" = queue.Queue()
        self._busy = False
        win = theme.SPACING_PX["window"]

        card = Card(self, p, "Mit Server koppeln")
        card.pack(fill="x", padx=win, pady=(win, 4))
        b = card.body
        tk.Label(b, text="Am Heimnetz-Server unter Einstellungen → Server-Modul → „Agenten koppeln“ einen Code "
                         "erzeugen und hier eingeben.", bg=p.c["card"], fg=p.c["muted"], font=p.font_small,
                 wraplength=440, justify="left", anchor="w").pack(anchor="w")

        self.server_var = tk.StringVar()
        self.url_var = tk.StringVar(value=self._initial_url())
        self.code_var = tk.StringVar()
        row = tk.Frame(b, bg=p.c["card"])
        row.pack(fill="x", pady=(8, 0))
        tk.Label(row, text="Gefundene Server", width=18, anchor="w", bg=p.c["card"], fg=p.c["text"],
                 font=p.font).pack(side="left")
        self.server_box = ttk.Combobox(row, textvariable=self.server_var, state="readonly", width=30)
        self.server_box.pack(side="left", fill="x", expand=True)
        self.server_box.bind("<<ComboboxSelected>>", self._pick)
        self.search_btn = flat_button(row, p, "Suchen", self.search, bg_key="card")
        self.search_btn.pack(side="left", padx=(6, 0))
        self.search_label = tk.Label(b, text="", bg=p.c["card"], fg=p.c["muted"], font=p.font_small, anchor="w")
        self.search_label.pack(anchor="w")

        for label, var, width in (("Adresse", self.url_var, 34), ("Kopplungscode", self.code_var, 12)):
            r = tk.Frame(b, bg=p.c["card"])
            r.pack(fill="x", pady=(6, 0))
            tk.Label(r, text=label, width=18, anchor="w", bg=p.c["card"], fg=p.c["text"], font=p.font).pack(side="left")
            entry = ttk.Entry(r, textvariable=var, width=width)
            entry.pack(side="left")
            if var is self.code_var:
                self.code_entry = entry
                entry.bind("<Return>", lambda e: self.pair())

        self.msg = tk.Label(self, text="", bg=p.c["background"], fg=p.c["muted"], font=p.font_small,
                            wraplength=460, justify="left", anchor="w")
        self.msg.pack(fill="x", padx=win)
        buttons = tk.Frame(self, bg=p.c["background"])
        buttons.pack(fill="x", padx=win, pady=(4, win))
        self.pair_btn = flat_button(buttons, p, "Koppeln", self.pair, primary=True, bg_key="background")
        self.pair_btn.pack(side="left")
        flat_button(buttons, p, "Abbrechen", self.destroy, bg_key="background").pack(side="left", padx=8)
        self.code_entry.focus_set()
        self.after(100, self._poll)
        self.search()

    @staticmethod
    def _initial_url() -> str:
        s = agent_settings.load()
        url = str(s.get("server_url") or "")
        return "" if url == agent_settings.DEFAULTS["server_url"] else url

    def _say(self, text: str, level: str = "muted") -> None:
        self.msg.config(text=text, fg=self.p.c["muted"] if level == "muted" else self.p.level(level))

    def _run(self, kind: str, fn) -> None:
        def worker() -> None:
            try:
                self._result.put((kind, True, fn()))
            except Exception as e:  # noqa: BLE001
                self._result.put((kind, False, e))
        threading.Thread(target=worker, daemon=True).start()

    def search(self) -> None:
        self.search_label.config(text="Suche im Heimnetz …")
        self._run("search", lambda: pairing.discover(timeout=3.0))

    def _pick(self, _event=None) -> None:
        i = self.server_box.current()
        if 0 <= i < len(self._found):
            self.url_var.set(self._found[i]["url"])
            self.code_entry.focus_set()

    def pair(self) -> None:
        if self._busy:
            return
        try:
            url = pairing.normalize_url(self.url_var.get())
        except pairing.PairError as e:
            self._say(str(e), "error")
            return
        code = self.code_var.get()
        s = agent_settings.load()
        self._busy = True
        self._say(f"Kopple mit {url} …")

        def job() -> tuple[str, dict]:
            with httpx.Client() as client:
                pairing.server_info(client, url)
                data = pairing.claim(client, url, code, s["device_name"], device_id_mod.device_id(),
                                     s["floor"], APP_VERSION)
            return url, data
        self._run("pair", job)

    def _poll(self) -> None:
        try:
            while True:
                kind, ok, value = self._result.get_nowait()
                if kind == "search":
                    self._found = value if ok else []
                    self.server_box.config(values=[f"{e['name']} ({e['url']})" for e in self._found])
                    if self._found:
                        self.search_label.config(text=f"{len(self._found)} Server gefunden")
                        if len(self._found) == 1 or not self.url_var.get():
                            self.server_box.current(0)
                            self._pick()
                    else:
                        self.search_label.config(text="Kein Server gefunden. Adresse unten eingeben, z. B. 192.168.1.78.")
                elif kind == "pair":
                    self._busy = False
                    if not ok:
                        self._say(str(value), "error")
                        continue
                    url, data = value
                    agent_settings.save_pairing(url, data["agent_token"], data.get("server_name") or url,
                                                data.get("agent_id") or "", data.get("config"))
                    name = data.get("server_name") or url
                    self.destroy()
                    self.on_paired(name)
                    return
        except queue.Empty:
            pass
        except tk.TclError:
            return
        try:
            self.after(100, self._poll)
        except tk.TclError:
            pass


# --------------------------------------------------------------------------- Hauptfenster

class AgentGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("760x680")
        self.root.minsize(620, 520)
        self._set_window_icon()

        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.status_queue: "queue.Queue[dict]" = queue.Queue()
        self.log_lines: list[str] = []
        self.worker_thread: Optional[threading.Thread] = None
        self.core: Optional[AgentCore] = None
        self._pending_restart = False
        self.status: dict = {"running": False}
        self.tray = None

        self._build()
        self._setup_tray()
        self.root.after(200, self._drain_queues)
        self.root.after(1000, self._tick)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # --- Aufbau -----------------------------------------------------------

    def _build(self) -> None:
        s = agent_settings.load()
        self.p = p = Palette(s["theme"])
        apply_ttk_theme(self.root, p)
        c = p.c
        win = theme.SPACING_PX["window"]
        gap = theme.SPACING_PX["card_gap"]

        # Titelleiste: Menü + App-Name links, Status-Chip rechts
        bar = tk.Frame(self.root, bg=c["title_bar"])
        bar.pack(fill="x")
        menu_btn = tk.Label(bar, text="☰", bg=c["title_bar"], fg=c["text"], font=p.font_app, padx=10, pady=6,
                            cursor="hand2")
        menu_btn.pack(side="left")
        menu_btn.bind("<Button-1>", lambda e: self._show_menu(menu_btn))
        menu_btn.bind("<Enter>", lambda e: menu_btn.config(bg=p.hover_bar))
        menu_btn.bind("<Leave>", lambda e: menu_btn.config(bg=c["title_bar"]))
        tk.Label(bar, text="NightmareCatcher", bg=c["title_bar"], fg=c["text"], font=p.font_app).pack(side="left")
        tk.Label(bar, text="Agent", bg=c["title_bar"], fg=c["accent"], font=p.font_app).pack(side="left", padx=(4, 0))
        self.summary_label = tk.Label(bar, text="", bg=c["title_bar"], fg=c["muted"], font=p.font_small)
        self.summary_label.pack(side="left", padx=(12, 0))
        self.chip = tk.Label(bar, text="", bg=c["title_bar"], fg=c["muted"], font=p.font_small, padx=10, pady=2)
        self.chip.pack(side="right", padx=win)

        self._menu = tk.Menu(self.root, tearoff=0, bg=c["card"], fg=c["text"], activebackground=c["accent"],
                             activeforeground=c["background"])
        self._menu.add_command(label="Mit Server koppeln …", command=self.open_pairing)
        self._menu.add_command(label="Einstellungen …", command=self.open_settings)
        self._menu.add_command(label="Dashboard öffnen", command=self.open_dashboard)
        self._menu.add_command(label="Verbindung testen", command=self.test_connection)
        self._menu.add_separator()
        self._menu.add_command(label="In Tray minimieren", command=self._minimize_to_tray)
        if autostart.is_supported():
            self._autostart_var = tk.BooleanVar(value=autostart.is_enabled(AUTOSTART_NAME))
            self._menu.add_checkbutton(label="Automatisch mit Windows starten",
                                       variable=self._autostart_var, command=self._toggle_autostart)
        self._menu.add_separator()
        self._menu.add_command(label="Beenden", command=self._quit_app)

        body = tk.Frame(self.root, bg=c["background"])
        body.pack(fill="both", expand=True, padx=win, pady=(win, 0))
        body.columnconfigure(0, weight=1, uniform="col")
        body.columnconfigure(1, weight=1, uniform="col")
        body.rowconfigure(4, weight=1)

        # Verbindung (WLAN-Telemetrie)
        self.conn_card = Card(body, p, "Verbindung")
        self.conn_card.grid(row=0, column=0, sticky="nsew", padx=(0, gap // 2), pady=(0, gap))
        self.conn_title = tk.Label(self.conn_card.body, text="", bg=c["card"], fg=c["text"], font=p.font_big, anchor="w")
        self.conn_title.pack(fill="x")
        self.signal_bar = Bar(self.conn_card.body, p)
        self.signal_bar.pack(fill="x", pady=(4, 6))
        self.conn_rows = KeyValueRows(self.conn_card.body, p)

        # Server
        self.server_card = Card(body, p, "Server")
        self.server_card.grid(row=0, column=1, sticky="nsew", padx=(gap // 2, 0), pady=(0, gap))
        self.server_rows = KeyValueRows(self.server_card.body, p)

        # Messziele
        self.targets_card = Card(body, p, "Messziele")
        self.targets_card.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(0, gap))
        self.targets_frame = tk.Frame(self.targets_card.body, bg=c["card"])
        self.targets_frame.pack(fill="x")
        for col, (text, weight) in enumerate([("", 0), ("Ziel", 3), ("Latenz", 1), ("Jitter", 1), ("Verlust", 1)]):
            self.targets_frame.columnconfigure(col, weight=weight)
            tk.Label(self.targets_frame, text=text, bg=c["card"], fg=c["muted"], font=p.font_small,
                     anchor="w").grid(row=0, column=col, sticky="w", padx=(0, 8))
        self._target_widgets: list[list[tk.Label]] = []

        # Aufträge & Traceroute
        self.activity_card = Card(body, p, "Aufträge & Traceroute")
        self.activity_card.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(0, gap))
        self.activity_rows = KeyValueRows(self.activity_card.body, p, wrap=560)

        # Aktionen
        actions = tk.Frame(body, bg=c["background"])
        actions.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(2, gap + 2))
        self.start_btn = flat_button(actions, p, "Agent starten", self.toggle_agent, primary=True, bg_key="background")
        self.start_btn.pack(side="left")
        flat_button(actions, p, "Es ruckelt gerade!", self.mark_now, bg_key="background").pack(side="left", padx=(6, 0))
        flat_button(actions, p, "Sofort messen", self.measure_now, bg_key="background").pack(side="left", padx=(6, 0))
        flat_button(actions, p, "Einstellungen", self.open_settings, bg_key="background").pack(side="right")
        flat_button(actions, p, "Dashboard", self.open_dashboard, bg_key="background").pack(side="right", padx=(0, 6))

        # Protokoll
        log_card = Card(body, p, "Protokoll")
        log_card.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(0, win))
        log_inner = tk.Frame(log_card.body, bg=c["graph_bg"])
        log_inner.pack(fill="both", expand=True)
        self.log_text = tk.Text(log_inner, height=7, state="disabled", wrap="word", bg=c["graph_bg"], fg=c["text"],
                                insertbackground=c["text"], relief="flat", highlightthickness=0, font=p.font_small,
                                padx=6, pady=4)
        scroll = ttk.Scrollbar(log_inner, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        if self.log_lines:
            self.log_text.config(state="normal")
            self.log_text.insert("end", "\n".join(self.log_lines[-300:]) + "\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")

        # Statuszeile
        foot = tk.Frame(self.root, bg=c["background"])
        foot.pack(fill="x", padx=win, pady=(0, 4))
        self.foot_label = tk.Label(foot, text="", bg=c["background"], fg=c["muted"], font=p.font_small, anchor="w")
        self.foot_label.pack(side="left")
        tk.Label(foot, text=f"Agent {APP_VERSION}", bg=c["background"], fg=c["muted"],
                 font=p.font_small).pack(side="right")

        self._refresh_summary(s)
        self._render()

    def _rebuild(self) -> None:
        for child in list(self.root.winfo_children()):
            if not isinstance(child, tk.Toplevel):
                child.destroy()
        self._build()

    def _show_menu(self, widget: tk.Widget) -> None:
        try:
            self._menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            self._menu.grab_release()

    def _refresh_summary(self, s: Optional[dict] = None) -> None:
        s = s or agent_settings.load()
        self.summary_label.config(text=f"{s['device_name']} · {s['floor']}")
        if not self.status.get("running"):
            self.status.update({"server_url": str(s["server_url"]).rstrip("/"),
                                "token_set": bool(s.get("agent_token")),
                                "paired": agent_settings.is_paired(s)})

    # --- Anzeige ------------------------------------------------------------

    def _render(self) -> None:
        p, s = self.p, self.status
        text, level = status_view.chip(s)
        self.chip.config(text=text, fg=p.level(level), bg=p.chip_bg(level))
        self.start_btn.config(text="Agent stoppen" if s.get("running") else "Agent starten")

        w = status_view.wlan_view(s)
        self.conn_title.config(text=w["title"])
        self.signal_bar.set(w["bar"], w["level"])
        self.conn_rows.set(w["rows"])
        ctype = s.get("connection_type")
        self.conn_card.set_chip(ctype or "", "ok" if ctype else "muted")

        self.server_rows.set(status_view.server_lines(s))
        srv = s.get("server")
        self.server_card.set_chip({"ok": "online", "offline": "offline", "auth": "Token",
                                   "duplicate": "doppelt"}.get(srv, ""),
                                  {"ok": "ok", "duplicate": "warning"}.get(srv, "error"))

        rows = status_view.target_rows(s)
        while len(self._target_widgets) < len(rows):
            r = len(self._target_widgets) + 1
            cells = [tk.Label(self.targets_frame, bg=p.c["card"], fg=p.c["text"], font=p.font, anchor="w")
                     for _ in range(5)]
            for col, cell in enumerate(cells):
                cell.grid(row=r, column=col, sticky="w", padx=(0, 8), pady=1)
            self._target_widgets.append(cells)
        for i, cells in enumerate(self._target_widgets):
            if i < len(rows):
                row = rows[i]
                color = p.c[row["level"]] if row["level"] != "muted" else p.c["muted"]
                cells[0].config(text="●", fg=color)
                cells[1].config(text=f"{row['label']}  {row['ip']}")
                cells[2].config(text=row["latency"])
                cells[3].config(text=row["jitter"])
                cells[4].config(text=row["loss"], fg=color if row["level"] in ("warning", "error") else p.c["text"])
                for cell in cells:
                    cell.grid()
            else:
                for cell in cells:
                    cell.grid_remove()
        n = s.get("events_last_cycle") or 0
        self.targets_card.set_chip(f"{n} auffällig" if n else ("" if not rows else "ok"),
                                   "warning" if n else "ok")
        if not rows:
            self.targets_card.sub.config(text="noch keine Messung")
        else:
            self.targets_card.sub.config(text=status_view.ago(s.get("last_cycle_ts")))

        self.activity_rows.set(status_view.activity_lines(s))
        self.foot_label.config(text=("Läuft" if s.get("running") else "Gestoppt")
                               + (f" · letzte Messung {status_view.ago(s.get('last_cycle_ts'))}"
                                  if s.get("last_cycle_ts") else ""))

    def _tick(self) -> None:
        try:
            self._render()  # "vor x s" aktuell halten
        except tk.TclError:
            return
        self.root.after(1000, self._tick)

    # --- Einstellungen ------------------------------------------------------

    def open_settings(self) -> None:
        SettingsDialog(self.root, self.p, on_saved=self._settings_saved, on_pair=self.open_pairing,
                       on_unpair=self._unpair)

    def open_pairing(self) -> None:
        PairDialog(self.root, self.p, on_paired=self._paired)

    def _paired(self, server_name: str) -> None:
        self._log(f"Mit {server_name} gekoppelt. Messtakt, Ziele und Schwellen kommen jetzt vom Server.")
        self._restart_or_start()

    def _unpair(self) -> None:
        agent_settings.unpair()
        self._log("Kopplung gelöst.")
        if self.core:
            self._pending_restart = False
            self.core.stop()
        self._refresh_summary()
        self._render()

    def _restart_or_start(self) -> None:
        self._refresh_summary()
        if self.worker_thread and self.worker_thread.is_alive():
            self._pending_restart = True
            if self.core:
                self.core.stop()
        else:
            self.start_agent()
        self._render()

    def _settings_saved(self) -> None:
        s = agent_settings.load()
        if s["theme"] != self.p.name:
            self._rebuild()
        self._refresh_summary(s)
        if self.worker_thread and self.worker_thread.is_alive():
            self._log("Einstellungen gespeichert - Agent startet mit den neuen Werten neu …")
            self._pending_restart = True
            if self.core:
                self.core.stop()
        else:
            self._log("Einstellungen gespeichert.")
        self._render()

    # --- Tray ---------------------------------------------------------------

    def _set_window_icon(self) -> None:
        """Fenster-/Taskleisten-Symbol aus den App-Icon-PNGs (Tk liest PNG selbst)."""
        try:
            from ncommon.tray import icon_path
        except Exception:
            return
        images = []
        for size in (64, 32, 16):
            p = icon_path(size)
            if p is None:
                continue
            try:
                images.append(tk.PhotoImage(file=str(p)))
            except tk.TclError:
                pass
        if images:
            self._icon_images = images  # Referenz halten, sonst räumt Tk die Bilder ab
            try:
                self.root.iconphoto(True, *images)
            except tk.TclError:
                pass

    def _setup_tray(self) -> None:
        try:
            import pystray
            from ncommon.tray import make_icon_image
        except Exception:
            return

        def on_show(icon, item) -> None:
            self.root.after(0, self._restore_window)

        def on_mark(icon, item) -> None:
            self.root.after(0, self.mark_now)

        def on_quit(icon, item) -> None:
            self.root.after(0, self._quit_app)

        self.tray = pystray.Icon(
            AUTOSTART_NAME, make_icon_image(), APP_TITLE,
            menu=pystray.Menu(
                pystray.MenuItem("Fenster anzeigen", on_show, default=True),
                pystray.MenuItem("Es ruckelt gerade!", on_mark),
                pystray.MenuItem("Beenden", on_quit),
            ),
        )
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _toggle_autostart(self) -> None:
        state = autostart.set_enabled(AUTOSTART_NAME, self._autostart_var.get())
        self._log("Autostart aktiviert." if state else "Autostart deaktiviert.")

    def _restore_window(self) -> None:
        self.root.deiconify()
        self.root.lift()

    def _minimize_to_tray(self) -> None:
        if self.tray:
            self.root.withdraw()
            self._log("In das Tray-Symbol minimiert - Agent läuft weiter. Beenden über Rechtsklick auf das Symbol.")
        else:
            self.root.iconify()

    def _join_worker(self, timeout: float = CLOSE_WAIT_S + 1.0) -> None:
        """Wartet nach dem Stopp kurz auf den Mess-Thread, damit laufende
        Traceroutes noch gesendet werden, bevor Client und Zwischenspeicher
        schließen."""
        t = self.worker_thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)

    def _quit_app(self) -> None:
        if self.core:
            self.core.stop()
            self._join_worker()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # --- Aktionen -------------------------------------------------------------

    def open_dashboard(self) -> None:
        url = agent_settings.load()["server_url"].rstrip("/")
        if url:
            webbrowser.open(url)
            self._log(f"Dashboard geöffnet: {url}")

    def test_connection(self) -> None:
        url = agent_settings.load()["server_url"].rstrip("/")
        self._log(f"Teste Verbindung zu {url} …")

        def worker() -> None:
            try:
                resp = httpx.get(f"{url}/api/version", timeout=5.0)
                if resp.status_code == 404:
                    resp = httpx.get(f"{url}/api/ping", timeout=5.0)
                resp.raise_for_status()
                version = ""
                try:
                    data = resp.json()
                    version = data.get("current") or data.get("version") or ""
                except Exception:
                    pass
                self.log_queue.put(f"Verbindung erfolgreich ({url}{', Server ' + version if version else ''}).")
            except Exception as e:
                self.log_queue.put(f"Verbindung fehlgeschlagen: {e}")

        threading.Thread(target=worker, daemon=True).start()

    def mark_now(self) -> None:
        if not (self.core and self.worker_thread and self.worker_thread.is_alive()):
            self._log("Bitte zuerst den Agent starten - der Marker braucht laufende Messungen.")
            return
        core = self.core
        threading.Thread(target=core.mark_now, daemon=True).start()

    def measure_now(self) -> None:
        if self.core and self.worker_thread and self.worker_thread.is_alive():
            self.core.wake.set()
            self._log("Messung wird sofort gestartet …")
        else:
            self._log("Agent läuft nicht.")

    def toggle_agent(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            if self.core:
                self.core.stop()
            self._log("Agent wird gestoppt …")
            return
        self.start_agent()

    def start_agent(self) -> None:
        s = agent_settings.load()
        if not s["device_name"] or not s["server_url"]:
            messagebox.showwarning("Einstellungen unvollständig",
                                   "Bitte zuerst Gerätename und Server-URL in den Einstellungen hinterlegen.")
            return
        cfg = agent_settings.to_agent_cfg(s)
        targets = build_targets(cfg)
        ready = threading.Event()
        self.worker_thread = threading.Thread(target=self._run_loop, args=(cfg, targets, ready), daemon=True)
        self.worker_thread.start()
        ready.wait(2.0)
        self._log(f"Agent gestartet. Ziele: {', '.join(label for label, _ in targets)}")

    def _run_loop(self, cfg: dict, targets: list[tuple[str, str]], ready: threading.Event) -> None:
        outbox = Outbox(OUTBOX_PATH)
        try:
            with httpx.Client(timeout=10.0) as client:
                core = AgentCore(cfg, targets, client, outbox=outbox, log=self.log_queue.put,
                                 device_id=device_id_mod.device_id(),
                                 on_status=self.status_queue.put,
                                 on_config=agent_settings.update_server_config)
                self.core = core
                ready.set()
                try:
                    core.run()
                finally:
                    core.close()  # wartet bis zu 5 s auf laufende Traceroutes
        except Exception as e:
            self.log_queue.put(f"Agent-Fehler: {e}")
        finally:
            ready.set()
            try:
                outbox.close()
            except Exception as e:
                self.log_queue.put(f"Zwischenspeicher konnte nicht geschlossen werden: {e}")
            self.log_queue.put(_STOPPED)

    # --- Protokoll -------------------------------------------------------------

    def _log(self, message: str) -> None:
        self.log_queue.put(message)

    def _drain_queues(self) -> None:
        changed = False
        while True:
            try:
                self.status = self.status_queue.get_nowait()
                changed = True
            except queue.Empty:
                break
        while True:
            try:
                message = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if message == _STOPPED:
                self.core = None
                self.status["running"] = False
                changed = True
                message = "Agent gestoppt."
                if self._pending_restart:
                    self._pending_restart = False
                    self.root.after(300, self.start_agent)
            self.log_lines.append(message)
            del self.log_lines[:-1000]
            self.log_text.config(state="normal")
            self.log_text.insert("end", message + "\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")
        if changed:
            self._render()
        self.root.after(200, self._drain_queues)

    def _on_close(self) -> None:
        if self.tray:
            self._minimize_to_tray()
            return
        if self.worker_thread and self.worker_thread.is_alive():
            if not messagebox.askyesno("Beenden", "Der Agent läuft noch. Trotzdem beenden?"):
                return
            if self.core:
                self.core.stop()
                self._join_worker()
        self.root.destroy()


def needs_pairing(s: dict) -> bool:
    """Erster Start: weder gekoppelt noch eine eigene Server-Adresse oder ein Token eingetragen."""
    return (not agent_settings.is_paired(s) and not s.get("agent_token")
            and str(s.get("server_url") or "") == agent_settings.DEFAULTS["server_url"])


def main() -> None:
    agent_settings.init()
    root = tk.Tk()
    gui = AgentGUI(root)
    if needs_pairing(agent_settings.load()):
        root.after(300, gui.open_pairing)  # erst koppeln, dann messen
    else:
        root.after(300, gui.start_agent)  # wie bisher: beim Öffnen sofort messen
    root.mainloop()


if __name__ == "__main__":
    main()
