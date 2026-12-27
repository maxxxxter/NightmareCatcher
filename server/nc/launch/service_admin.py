"""Dienst einrichten, entfernen, starten, stoppen (P16).

    NightmareCatcher-Server.exe service install [--from-dir ORDNER] [--ui-user DOMÄNE\\Name]
                                                [--account local-system] [--no-firewall] [--no-start]
    NightmareCatcher-Server.exe service uninstall [--keep-data]
    NightmareCatcher-Server.exe service start|stop|restart|status

install braucht Administratorrechte (das Tray-Menü holt sie per UAC) und macht:
1. Programm nach ``%ProgramFiles%\\NightmareCatcher`` kopieren. Ein Dienst darf nicht
   aus einem Ordner laufen, in den der Nutzer schreiben kann (sonst könnte jedes
   Programm des Nutzers die EXE tauschen und mit Dienstrechten laufen).
2. Daten aus dem alten Desktop-Ordner nach ``%ProgramData%\\NightmareCatcher``
   umziehen (migrate.py).
3. Dienst anlegen: Start automatisch beim Hochfahren (ohne Anmeldung), Dienstkonto
   ``NT SERVICE\\NightmareCatcher`` (virtuelles Konto, keine Admin-Rechte), Wiederanlauf
   nach 5 s, 15 s, 60 s, Zähler nach einem Tag zurück.
4. Rechte am Datenordner: nur SYSTEM, Administratoren, Dienstkonto (ändern) und der
   einrichtende Nutzer (lesen; für Tray und Fenster, siehe uikey.py).
5. Firewall-Regel für das Programm (nur privates Netz und Domäne). Wirkt erst, wenn das
   Server-Modul an ist; ohne Server-Modul lauscht der Kern nur auf 127.0.0.1.
6. Dienst starten und warten, bis er antwortet.

Alle Schritte gehen über ``Runner`` (sc.exe, icacls, netsh), damit sie ohne Windows testbar sind.
Ausgaben stehen zusätzlich in ``%ProgramData%\\NightmareCatcher\\service-admin.log``.
"""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from nc.launch import elevate, migrate, paths, winservice

SERVICE = paths.SERVICE_NAME
VIRTUAL_ACCOUNT = f"NT SERVICE\\{SERVICE}"
FIREWALL_RULE = "NightmareCatcher Server"
RECORD_FILE = "service.json"
ADMIN_LOG = "service-admin.log"
SID_SYSTEM = "*S-1-5-18"
SID_ADMINS = "*S-1-5-32-544"

EXIT_OK, EXIT_ERROR, EXIT_NOT_ADMIN, EXIT_BUSY = 0, 1, 2, 3


class AdminError(RuntimeError):
    def __init__(self, message: str, code: int = EXIT_ERROR):
        super().__init__(message)
        self.code = code


class Runner:
    """Führt Systembefehle aus; Tests ersetzen das durch eine Aufzeichnung."""

    def run(self, cmd: Sequence[str], check: bool = True) -> subprocess.CompletedProcess:
        proc = subprocess.run(list(cmd), capture_output=True, text=True, timeout=120,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if check and proc.returncode != 0:
            out = (proc.stdout or "") + (proc.stderr or "")
            raise AdminError(f"Befehl fehlgeschlagen ({proc.returncode}): {' '.join(cmd)}\n{out.strip()}")
        return proc


class Ctx:
    def __init__(self, runner: Optional[Runner] = None, data_dir: Optional[Path] = None,
                 install_dir: Optional[Path] = None, say: Optional[Callable[[str], None]] = None,
                 state: Callable[[], Optional[str]] = winservice.query_state,
                 sleep: Callable[[float], None] = time.sleep):
        self.runner = runner or Runner()
        self.data_dir = Path(data_dir) if data_dir else paths.program_data_dir()
        self.install_dir = Path(install_dir) if install_dir else paths.program_files_dir()
        self.state = state
        self.sleep = sleep
        self._say = say

    def say(self, msg: str) -> None:
        if self._say is not None:
            self._say(msg)
            return
        if sys.stdout is not None:
            try:
                print(msg, flush=True)
            except (UnicodeError, OSError, ValueError):
                # Konsole in cp1252 o. Ä.: Ausgabe darf nie den Ablauf abbrechen (die
                # Logdatei unten bekommt die Meldung trotzdem vollständig).
                try:
                    enc = getattr(sys.stdout, "encoding", None) or "ascii"
                    print(msg.encode(enc, errors="replace").decode(enc), flush=True)
                except Exception:  # noqa: BLE001
                    pass
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with open(self.data_dir / ADMIN_LOG, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
        except OSError:
            pass

    def run(self, cmd: Sequence[str], check: bool = True) -> subprocess.CompletedProcess:
        return self.runner.run(cmd, check=check)


# --- Bausteine (rein, testbar) -------------------------------------------------

def service_command(exe: Path, frozen: bool, run_py: Optional[Path] = None) -> str:
    """binPath für sc.exe: Programm mit --service."""
    parts = [str(exe)] if frozen else [str(exe), str(run_py)]
    return subprocess.list2cmdline(parts + ["--service"])


def account_for(name: str) -> str:
    return "LocalSystem" if name.lower().replace("-", "").replace("_", "") in ("localsystem", "system") \
        else VIRTUAL_ACCOUNT


def create_commands(bin_path: str, account: str, exists: bool) -> list[list[str]]:
    base = ["sc", "config" if exists else "create", SERVICE, "binPath=", bin_path, "start=", "auto",
            "obj=", account, "DisplayName=", winservice.DISPLAY_NAME]
    if not exists:
        base[5:5] = ["type=", "own"]
    return [
        base,
        ["sc", "description", SERVICE, winservice.DESCRIPTION],
        # Virtuelles Dienstkonto braucht eine Dienst-SID.
        ["sc", "sidtype", SERVICE, "unrestricted"],
        # Wiederanlauf: nach 5 s, 15 s, 60 s; Zähler nach 24 h zurück. failureflag 1:
        # auch bei Stopp mit Fehlercode (nicht nur bei Absturz) neu starten.
        ["sc", "failure", SERVICE, "reset=", "86400", "actions=", "restart/5000/restart/15000/restart/60000"],
        ["sc", "failureflag", SERVICE, "1"],
    ]


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


ACL_SCRIPT = """$ErrorActionPreference = 'Stop'
$d = Get-Item -LiteralPath {path}
$acl = $d.GetAccessControl('Access')
$acl.SetAccessRuleProtection($true, $false)
foreach ($r in @($acl.GetAccessRules($true, $false, [System.Security.Principal.SecurityIdentifier]))) {{
  [void]$acl.RemoveAccessRuleSpecific($r)
}}
$inh = [System.Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'
$prop = [System.Security.AccessControl.PropagationFlags]::None
function Grant($id, $rights) {{
  if ($id -like 'S-1-*') {{ $sid = New-Object System.Security.Principal.SecurityIdentifier $id }}
  else {{ $sid = (New-Object System.Security.Principal.NTAccount $id).Translate([System.Security.Principal.SecurityIdentifier]) }}
  $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule $sid, $rights, $inh, $prop, 'Allow'))
}}
{grants}
$d.SetAccessControl($acl)
"""


def acl_commands(data_dir: Path, account: str, ui_user: Optional[str]) -> list[list[str]]:
    """Rechte am Datenordner VOLLSTÄNDIG ersetzen (nicht ergänzen): Erst die DACL des
    Ordners in einem Schritt auf genau die erlaubten Konten setzen (alte explizite
    Freigaben, z. B. ein früherer --ui-user, fallen weg), dann alle Dateien darunter
    auf reine Vererbung zurücksetzen. Der Ordner ist dabei nie offener als vorher."""
    grants = ["Grant 'S-1-5-18' 'FullControl'", "Grant 'S-1-5-32-544' 'FullControl'"]
    if account == VIRTUAL_ACCOUNT:
        grants.append(f"Grant {_ps_quote(VIRTUAL_ACCOUNT)} 'Modify'")
    if ui_user:
        grants.append(f"Grant {_ps_quote(ui_user)} 'ReadAndExecute'")
    script = ACL_SCRIPT.format(path=_ps_quote(str(data_dir)), grants="\n".join(grants))
    return [
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        ["icacls", str(Path(data_dir) / "*"), "/reset", "/T", "/C", "/Q"],
    ]


def firewall_commands(exe: Path, port: int) -> list[list[str]]:
    return [
        ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={FIREWALL_RULE}"],
        ["netsh", "advfirewall", "firewall", "add", "rule", f"name={FIREWALL_RULE}", "dir=in", "action=allow",
         f"program={exe}", "protocol=TCP", f"localport={port}", "profile=private,domain", "enable=yes"],
    ]


def port_answers(port: int, timeout: float = 1.0) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=timeout).close()
        return True
    except OSError:
        return False


def read_record(data_dir: Path) -> dict:
    try:
        return json.loads((Path(data_dir) / RECORD_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def configured_port(data_dir: Path) -> int:
    from nc.core.config import load_config
    return load_config(str(Path(data_dir) / paths.CONFIG_NAME)).server.port


# --- Abläufe ---------------------------------------------------------------------

def _wait_state(ctx: Ctx, wanted: set, seconds: float) -> Optional[str]:
    end = time.monotonic() + seconds
    state = ctx.state()
    while state not in wanted and time.monotonic() < end:
        ctx.sleep(0.5)
        state = ctx.state()
    return state


def stop(ctx: Ctx) -> None:
    state = ctx.state()
    if state is None:
        raise AdminError("Der Dienst ist nicht eingerichtet.")
    if state != "stopped":
        ctx.run(["sc", "stop", SERVICE], check=False)
        state = _wait_state(ctx, {"stopped"}, 45)
        if state != "stopped":
            raise AdminError(f"Dienst hält nicht an (Zustand: {state}).")
    ctx.say("Dienst gestoppt.")


def start(ctx: Ctx, wait_http: bool = True) -> None:
    if ctx.state() is None:
        raise AdminError("Der Dienst ist nicht eingerichtet.")
    if ctx.state() != "running":
        ctx.run(["sc", "start", SERVICE], check=False)
    state = _wait_state(ctx, {"running"}, 60)
    if state != "running":
        raise AdminError(f"Dienst startet nicht (Zustand: {state}). Log: {ctx.data_dir / paths.LOG_NAME}")
    if wait_http:
        port = configured_port(ctx.data_dir)
        end = time.monotonic() + 90
        while not port_answers(port) and time.monotonic() < end:
            ctx.sleep(1)
        if not port_answers(port):
            raise AdminError(f"Dienst läuft, antwortet aber nicht auf Port {port}. "
                             f"Log: {ctx.data_dir / paths.LOG_NAME}")
    ctx.say("Dienst läuft.")


def install(ctx: Ctx, from_dir: Optional[Path], ui_user: Optional[str], account_name: str = "virtual",
            firewall: bool = True, do_start: bool = True, source_exe: Optional[Path] = None,
            frozen: Optional[bool] = None, from_db: Optional[Path] = None,
            from_config: Optional[Path] = None) -> dict:
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    source_exe = Path(source_exe or sys.executable)
    account = account_for(account_name)
    state = ctx.state()
    exists = state is not None

    ctx.say(f"Einrichten: Dienstzustand {state or 'nicht eingerichtet'}, Konto {account}.")
    # Läuft noch ein Desktop-Kern auf dem Port, gäbe es zwei Instanzen auf einer DB.
    if from_config and Path(from_config).is_file():
        from nc.core.config import load_config
        port = load_config(str(from_config)).server.port
    else:
        port_cfg_dir = from_dir if from_dir and (Path(from_dir) / paths.CONFIG_NAME).is_file() else ctx.data_dir
        port = configured_port(port_cfg_dir)
    if state != "running" and port_answers(port):
        raise AdminError(f"Auf Port {port} läuft noch ein NightmareCatcher (Desktop/Tray). "
                         "Bitte dort erst „Beenden“ wählen und dann erneut einrichten.", EXIT_BUSY)
    if exists and state != "stopped":
        stop(ctx)

    # 1. Programm an einen geschützten Ort
    if frozen:
        ctx.install_dir.mkdir(parents=True, exist_ok=True)
        exe = ctx.install_dir / paths.EXE_NAME
        if source_exe.resolve() != exe.resolve():
            shutil.copy2(source_exe, exe)
            ctx.say(f"Programm kopiert nach {exe}.")
        bin_path = service_command(exe, frozen=True)
    else:
        exe = source_exe
        run_py = Path(elevate.self_command()[-1])
        bin_path = service_command(exe, frozen=False, run_py=run_py)
        ctx.say("Hinweis: Start aus dem Quellcode – der Dienst nutzt diese Python-Umgebung direkt.")

    # 2. Daten umziehen
    ctx.say(f"Übernehme Daten aus {from_dir or '-'} nach {ctx.data_dir} …")
    res = migrate.migrate_into(Path(from_dir) if from_dir else None, ctx.data_dir,
                               source_db=Path(from_db) if from_db else None,
                               source_config=Path(from_config) if from_config else None)
    if res.copied_db:
        ctx.say(f"Datenbank übernommen: {res.source_db} → {res.target_db}")
    if res.copied_config:
        ctx.say("config.yaml übernommen.")
    for note in res.notes:
        ctx.say(note)

    try:
        record = _register(ctx, bin_path, account, exists, exe, from_dir, ui_user, firewall, do_start,
                           source_db=res.source_db if res.copied_db else None)
    except Exception:
        _rollback(ctx, res, created=not exists)
        raise
    ctx.say(f"Fertig. NightmareCatcher läuft als Dienst; Daten: {ctx.data_dir}")
    return record


def _rollback(ctx: Ctx, res: migrate.MigrationResult, created: bool) -> None:
    """Einrichten gescheitert: alte Desktop-DB wieder an ihren Platz, neu angelegten Dienst entfernen."""
    if ctx.state() not in (None, "stopped"):
        ctx.run(["sc", "stop", SERVICE], check=False)
        _wait_state(ctx, {"stopped"}, 30)
    if created and ctx.state() is not None:
        ctx.run(["sc", "delete", SERVICE], check=False)
    if res.copied_db and res.source_db is not None:
        try:
            if res.target_db is not None and res.target_db.exists():
                res.target_db.unlink()      # sonst nähme der nächste Versuch diese Kopie statt der aktuellen DB
            migrate.undo_retire(res.source_db)
            ctx.say(f"Einrichten abgebrochen; {res.source_db} ist wieder in Gebrauch.")
        except OSError as e:
            ctx.say(f"Einrichten abgebrochen; alte DB bitte von Hand zurückbenennen: {e}")


def _register(ctx: Ctx, bin_path: str, account: str, exists: bool, exe: Path, from_dir: Optional[Path],
              ui_user: Optional[str], firewall: bool, do_start: bool,
              source_db: Optional[Path] = None) -> dict:
    # 3. Dienst anlegen bzw. anpassen
    ctx.say("Lege Dienst an …")
    for cmd in create_commands(bin_path, account, exists):
        ctx.run(cmd)
    ctx.say(f"Dienst {'aktualisiert' if exists else 'angelegt'}: Start automatisch, Konto {account}, "
            "Wiederanlauf nach 5/15/60 s.")

    # 4. Rechte am Datenordner (das virtuelle Konto gibt es erst nach sc create). Der
    # Schlüssel der Oberfläche wird neu erzeugt: wer ihn vorher lesen durfte, hat ihn danach nicht.
    try:
        (ctx.data_dir / "ui-key").unlink()
    except OSError:
        pass
    for cmd in acl_commands(ctx.data_dir, account, ui_user):
        ctx.run(cmd)
    ctx.say(f"Rechte am Datenordner {ctx.data_dir} gesetzt"
            f"{f' (lesen auch für {ui_user})' if ui_user else ''}.")

    # 5. Firewall
    port = configured_port(ctx.data_dir)
    if firewall:
        cmds = firewall_commands(exe, port)
        ctx.run(cmds[0], check=False)
        ctx.run(cmds[1])
        ctx.say(f"Firewall-Regel „{FIREWALL_RULE}“ für TCP {port} (privat/Domäne) angelegt.")

    previous = read_record(ctx.data_dir)
    if source_db:
        provenance = {"source_dir": str(Path(from_dir).resolve()) if from_dir else None,
                      "source_db": str(Path(source_db).resolve())}
    else:
        # Kein neuer Umzug (z. B. Kontowechsel): Herkunft der Daten vom ersten Einrichten behalten,
        # sonst wüsste uninstall nicht mehr, wohin die DB zurück gehört.
        provenance = {"source_dir": previous.get("source_dir") or (str(Path(from_dir).resolve()) if from_dir else None),
                      "source_db": previous.get("source_db")}
    record = {"installed_at": int(time.time()), "exe": str(exe), "account": account, **provenance,
              "ui_user": ui_user, "firewall": firewall, "port": port}
    (ctx.data_dir / RECORD_FILE).write_text(json.dumps(record, indent=2), encoding="utf-8")

    # 6. Starten
    if do_start:
        ctx.say("Starte Dienst …")
        start(ctx)
    return record


def uninstall(ctx: Ctx, keep_data: bool = False) -> None:
    state = ctx.state()
    record = read_record(ctx.data_dir)
    if state is None:
        ctx.say("Dienst war nicht eingerichtet.")
    else:
        if state != "stopped":
            stop(ctx)
        ctx.run(["sc", "delete", SERVICE])
        ctx.say("Dienst entfernt.")
    ctx.run(firewall_commands(Path("."), 0)[0], check=False)
    back = record.get("source_dir")
    if back and not keep_data:
        try:
            src_db = record.get("source_db")
            restored = migrate.restore(ctx.data_dir, Path(back), Path(src_db) if src_db else None)
        except Exception as e:  # noqa: BLE001
            # service.json bleibt, damit ein erneutes "service uninstall" den Rückweg wiederholen kann.
            raise AdminError(f"Dienst entfernt, aber die Daten konnten nicht nach {back} zurückkopiert "
                             f"werden: {e}. Ursache beheben und „service uninstall“ erneut ausführen; "
                             f"die Daten liegen sicher in {ctx.data_dir}.") from e
        if restored:
            ctx.say(f"Daten zurück nach {restored} kopiert (Kopie bleibt in {ctx.data_dir}).")
    exe = Path(record.get("exe") or ctx.install_dir / paths.EXE_NAME)
    if exe.parent == ctx.install_dir and exe.exists() and exe.resolve() != Path(sys.executable).resolve():
        try:
            exe.unlink()
            ctx.install_dir.rmdir()
        except OSError:
            pass
    try:
        (ctx.data_dir / RECORD_FILE).unlink()
    except OSError:
        pass
    ctx.say(f"Fertig. Datenordner {ctx.data_dir} bleibt als Sicherung erhalten.")


def status(ctx: Ctx) -> dict:
    record = read_record(ctx.data_dir)
    info = {"installed": ctx.state() is not None, "state": ctx.state(), "data_dir": str(ctx.data_dir), **record}
    ctx.say(json.dumps(info, ensure_ascii=False))
    return info


# --- Kommandozeile ---------------------------------------------------------------

NEEDS_ADMIN = {"install", "uninstall", "start", "stop", "restart"}


def main(argv: Sequence[str], ctx: Optional[Ctx] = None) -> int:
    parser = argparse.ArgumentParser(prog="NightmareCatcher-Server.exe service",
                                     description="NightmareCatcher als Windows-Dienst verwalten")
    parser.add_argument("action", choices=["install", "uninstall", "start", "stop", "restart", "status"])
    parser.add_argument("--from-dir", help="alter Desktop-Ordner mit config.yaml/netdiag.db (Umzug)")
    parser.add_argument("--from-db", help="Datenbank des Desktop-Kerns, falls nicht laut config.yaml im Ordner")
    parser.add_argument("--from-config", help="config.yaml des Desktop-Kerns, falls nicht im Ordner (NETDIAG_CONFIG)")
    parser.add_argument("--ui-user", help="Nutzer, dessen Tray/Fenster den Dienst ansprechen darf")
    parser.add_argument("--account", default="virtual", help="virtual (Standard) oder local-system")
    parser.add_argument("--no-firewall", action="store_true")
    parser.add_argument("--no-start", action="store_true")
    parser.add_argument("--keep-data", action="store_true", help="beim Entfernen Daten nicht zurückkopieren")
    args = parser.parse_args(list(argv))
    ctx = ctx or Ctx()
    try:
        if not winservice.is_supported():
            raise AdminError("Der Dienst ist nur unter Windows verfügbar.")
        if args.action in NEEDS_ADMIN and not elevate.is_admin():
            raise AdminError("Dafür braucht es Administratorrechte (als Administrator ausführen).", EXIT_NOT_ADMIN)
        if args.action == "install":
            install(ctx, Path(args.from_dir) if args.from_dir else None,
                    args.ui_user or elevate.current_user(), args.account,
                    firewall=not args.no_firewall, do_start=not args.no_start,
                    from_db=Path(args.from_db) if args.from_db else None,
                    from_config=Path(args.from_config) if args.from_config else None)
        elif args.action == "uninstall":
            uninstall(ctx, keep_data=args.keep_data)
        elif args.action == "start":
            start(ctx)
        elif args.action == "stop":
            stop(ctx)
        elif args.action == "restart":
            stop(ctx)
            start(ctx)
        else:
            status(ctx)
        return EXIT_OK
    except AdminError as e:
        ctx.say(f"FEHLER: {e}")
        return e.code
    except Exception as e:  # noqa: BLE001
        ctx.say(f"FEHLER: {e!r}")
        return EXIT_ERROR
