"""Umzug bestehender Daten in den Dienst-Datenordner und zurück (P16).

Beim Einrichten des Dienstes:
- config.yaml wird kopiert (falls im Ziel noch keine liegt).
- Die Datenbank (database.path aus der alten config.yaml, sonst netdiag.db) wird über
  die SQLite-Sicherungs-API kopiert. Das ergibt eine in sich stimmige Kopie, auch
  wenn noch WAL-Dateien daneben liegen.
- Die alte Datenbank wird danach in ``netdiag.db.im-dienst`` umbenannt und eine
  Hinweisdatei ``DATEN-IM-DIENST.txt`` angelegt. So läuft ein versehentlich
  gestartetes altes Desktop-Programm nicht mit einer zweiten, veralteten DB weiter.
- Liegt im Ziel schon eine Datenbank (Dienst war früher eingerichtet), wird nichts
  überschrieben.

Beim Entfernen des Dienstes (``restore``) wandert die aktuelle Datenbank zurück in
den Ordner, aus dem sie gekommen ist; die Kopie im Dienst-Datenordner bleibt als
Sicherung liegen.
"""
from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from nc.launch.paths import CONFIG_NAME, DB_NAME, resolve_db_path

MOVED_SUFFIX = ".im-dienst"
NOTE_NAME = "DATEN-IM-DIENST.txt"
WAL_SUFFIXES = ("-wal", "-shm")


@dataclass
class MigrationResult:
    copied_config: bool = False
    copied_db: bool = False
    source_db: Optional[Path] = None
    target_db: Optional[Path] = None
    notes: list[str] = field(default_factory=list)


def source_db_path(source_dir: Path) -> Path:
    """Datenbank des alten Desktop-Ordners laut dessen config.yaml."""
    configured = DB_NAME
    cfg = Path(source_dir) / CONFIG_NAME
    if cfg.is_file():
        try:
            raw = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
            configured = (raw.get("database") or {}).get("path") or DB_NAME
        except (OSError, yaml.YAMLError):
            pass
    return resolve_db_path(str(configured), Path(source_dir))


COPY_TIMEOUT_SECONDS = 120


def sqlite_copy(src: Path, dst: Path, timeout: float = COPY_TIMEOUT_SECONDS) -> None:
    """Stimmige Kopie über die Sicherungs-API; Ziel erst am Ende an seinen Platz.

    Die Quelle wird normal (lesend und schreibend) geöffnet: Nach einem Absturz muss
    SQLite das WAL wiederherstellen können, rein lesend ginge das nicht. Hält ein
    anderer Prozess die DB dauerhaft gesperrt, bricht die Kopie nach ``timeout``
    Sekunden ab, statt ewig zu warten (die Sicherungs-API wiederholt sonst endlos)."""
    import time

    tmp = dst.with_name(dst.name + ".neu")
    if tmp.exists():
        tmp.unlink()
    deadline = time.monotonic() + timeout

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError(f"{src} ist von einem anderen Programm gesperrt (läuft NightmareCatcher noch?)")

    s = sqlite3.connect(str(src), timeout=min(30.0, timeout))
    try:
        d = sqlite3.connect(str(tmp))
        try:
            s.backup(d, pages=256, progress=progress, sleep=0.1)
            d.commit()
            ok = d.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            d.close()
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise
    finally:
        s.close()
    if ok != "ok":
        tmp.unlink()
        raise RuntimeError(f"Kopie von {src} ist beschädigt: {ok}")
    for suffix in WAL_SUFFIXES:          # verwaiste WAL-Dateien gehören zur alten Ziel-DB
        stale = Path(str(dst) + suffix)
        if stale.exists():
            stale.unlink()
    tmp.replace(dst)


def _checkpoint(db: Path) -> None:
    """Bestätigte Transaktionen aus dem WAL in die DB-Datei schreiben (best effort)."""
    try:
        con = sqlite3.connect(str(db), timeout=10)
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()
    except sqlite3.Error:
        pass


def _retire(db: Path, target_dir: Path) -> None:
    """Alte DB stilllegen. WAL/SHM wandern mit (nie löschen): Konnte der Checkpoint nicht
    alles übernehmen, bleibt die alte DB samt WAL vollständig und lässt sich zurückholen."""
    _checkpoint(db)
    moved = db.with_name(db.name + MOVED_SUFFIX)
    for p in [moved] + [Path(str(moved) + sfx) for sfx in WAL_SUFFIXES]:
        if p.exists():
            p.unlink()
    db.replace(moved)
    for suffix in WAL_SUFFIXES:
        side = Path(str(db) + suffix)
        if side.exists():
            side.replace(Path(str(moved) + suffix))
    (db.parent / NOTE_NAME).write_text(
        "NightmareCatcher läuft jetzt als Windows-Dienst.\n"
        f"Die Daten liegen in {target_dir}.\n"
        f"{moved.name} ist der Stand beim Umzug und wird nicht mehr benutzt.\n"
        "Beim Entfernen des Dienstes wandern die Daten hierher zurück.\n", encoding="utf-8")


def undo_retire(db: Path) -> None:
    """Gegenstück zu _retire (Einrichten gescheitert)."""
    moved = db.with_name(db.name + MOVED_SUFFIX)
    if moved.exists() and not db.exists():
        moved.replace(db)
        for suffix in WAL_SUFFIXES:
            side = Path(str(moved) + suffix)
            if side.exists() and not Path(str(db) + suffix).exists():
                side.replace(Path(str(db) + suffix))
    note = db.parent / NOTE_NAME
    try:
        if note.exists():
            note.unlink()
    except OSError:
        pass


def migrate_into(source_dir: Optional[Path], target_dir: Path, retire_source: bool = True,
                 source_db: Optional[Path] = None, source_config: Optional[Path] = None) -> MigrationResult:
    """source_db/source_config: tatsächlich vom Desktop-Kern genutzte Dateien (z. B. per
    NETDIAG_CONFIG abweichend); ohne Angabe gilt config.yaml im source_dir."""
    res = MigrationResult()
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    res.target_db = target_dir / DB_NAME
    if source_dir is None:
        res.notes.append("Kein alter Datenordner angegeben; der Dienst startet mit leerer Datenbank.")
        return res
    source_dir = Path(source_dir)
    if source_dir.resolve() == target_dir.resolve():
        res.notes.append("Alter und neuer Datenordner sind gleich; nichts zu verschieben.")
        return res

    src_cfg = Path(source_config) if source_config else source_dir / CONFIG_NAME
    dst_cfg = target_dir / CONFIG_NAME
    if src_cfg.is_file() and not dst_cfg.exists():
        shutil.copy2(src_cfg, dst_cfg)
        res.copied_config = True

    src_db = Path(source_db) if source_db else source_db_path(source_dir)
    res.source_db = src_db
    if not src_db.is_file():
        res.notes.append(f"Keine Datenbank in {source_dir} gefunden; der Dienst startet mit leerer Datenbank.")
        return res
    if res.target_db.exists():
        res.notes.append(f"Im Dienst-Datenordner liegt schon eine Datenbank; {src_db} bleibt unverändert.")
        return res
    sqlite_copy(src_db, res.target_db)
    try:
        if retire_source:
            _retire(src_db, target_dir)
    except BaseException:
        # Eigene Rücknahme (z. B. Datenträger voll beim Hinweis): alte DB wieder an ihren
        # Platz, Zielkopie weg, sonst nähme ein neuer Versuch die veraltete Kopie.
        undo_retire(src_db)
        if res.target_db.exists():
            res.target_db.unlink()
        raise
    res.copied_db = True
    return res


def restore(target_dir: Path, back_to: Path, dest_db: Optional[Path] = None) -> Optional[Path]:
    """Beim Entfernen des Dienstes: aktuelle DB zurück in den alten Desktop-Ordner.
    Gibt den Zielpfad zurück oder None, wenn nichts zu tun war."""
    src = Path(target_dir) / DB_NAME
    back_to = Path(back_to)
    if not src.is_file() or not back_to.is_dir():
        return None
    # dest_db: beim Einrichten festgehaltener tatsächlicher Pfad (z. B. per NETDIAG_CONFIG)
    dst = Path(dest_db) if dest_db else source_db_path(back_to)
    if not dst.parent.is_dir():
        return None
    if dst.exists():
        old = dst.with_name(dst.name + ".vor-dienst-entfernen")
        if old.exists():
            old.unlink()
        dst.replace(old)
    sqlite_copy(src, dst)
    moved = dst.with_name(dst.name + MOVED_SUFFIX)
    for p in [moved] + [Path(str(moved) + sfx) for sfx in WAL_SUFFIXES]:
        if p.exists():
            p.unlink()
    for note in {back_to / NOTE_NAME, dst.parent / NOTE_NAME}:
        if note.exists():
            note.unlink()
    return dst
