"""P16: Dienst einrichten/entfernen – Befehle und Abläufe ohne echtes Windows."""
import sqlite3
import subprocess
from pathlib import Path

import pytest
import yaml

from nc.launch import migrate, service_admin as sa, winservice


class FakeRunner:
    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on

    def run(self, cmd, check=True):
        self.calls.append(list(cmd))
        if self.fail_on and self.fail_on(cmd):
            if check:
                raise sa.AdminError("simuliert: " + " ".join(cmd))
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


class FakeSCM:
    """Zustand des Dienstes, gesteuert über die sc-Aufrufe des FakeRunners."""

    def __init__(self, runner, state=None):
        self.runner, self._state, self._seen = runner, state, 0

    def __call__(self):
        for cmd in self.runner.calls[self._seen:]:
            if cmd[:2] == ["sc", "create"]:
                self._state = "stopped"
            elif cmd[:2] == ["sc", "start"]:
                self._state = "running"
            elif cmd[:2] == ["sc", "stop"]:
                self._state = "stopped"
            elif cmd[:2] == ["sc", "delete"]:
                self._state = None
        self._seen = len(self.runner.calls)
        return self._state


def _ctx(tmp_path, runner, state=None, msgs=None):
    scm = FakeSCM(runner, state)
    return sa.Ctx(runner=runner, data_dir=tmp_path / "ProgramData" / "NightmareCatcher",
                  install_dir=tmp_path / "Program Files" / "NightmareCatcher",
                  say=(msgs.append if msgs is not None else (lambda m: None)), state=scm, sleep=lambda s: None)


def _desktop(tmp_path, port=8599):
    d = tmp_path / "Downloads"
    d.mkdir()
    (d / "config.yaml").write_text(yaml.safe_dump({"server": {"port": port}}))
    con = sqlite3.connect(str(d / "netdiag.db"))
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO settings VALUES ('marker', 'desktop')")
    con.commit()
    con.close()
    exe = d / "NightmareCatcher-Server.exe"
    exe.write_bytes(b"MZ fake")
    return d, exe


def test_service_command_quotes_path():
    cmd = sa.service_command(Path(r"C:\Program Files\NightmareCatcher\NightmareCatcher-Server.exe"), frozen=True)
    assert cmd == r'"C:\Program Files\NightmareCatcher\NightmareCatcher-Server.exe" --service'


def test_create_commands_virtual_account_auto_start_and_recovery():
    cmds = sa.create_commands("x --service", sa.VIRTUAL_ACCOUNT, exists=False)
    create = cmds[0]
    assert create[:3] == ["sc", "create", "NightmareCatcher"]
    assert create[create.index("start=") + 1] == "auto"
    assert create[create.index("obj=") + 1] == r"NT SERVICE\NightmareCatcher"
    failure = next(c for c in cmds if c[1] == "failure")
    assert failure[failure.index("actions=") + 1] == "restart/5000/restart/15000/restart/60000"
    assert ["sc", "failureflag", "NightmareCatcher", "1"] in cmds
    assert ["sc", "sidtype", "NightmareCatcher", "unrestricted"] in cmds
    assert sa.create_commands("x", "LocalSystem", exists=True)[0][1] == "config"
    assert sa.account_for("local-system") == "LocalSystem"
    assert sa.account_for("virtual") == sa.VIRTUAL_ACCOUNT


def test_acl_replaces_whole_dacl(tmp_path):
    ps, reset = sa.acl_commands(tmp_path, sa.VIRTUAL_ACCOUNT, r"PC\o'brien")
    script = ps[-1]
    assert ps[0] == "powershell" and "SetAccessRuleProtection($true, $false)" in script
    # alle vorhandenen expliziten Regeln werden entfernt (z. B. ein früherer --ui-user)
    assert "RemoveAccessRuleSpecific" in script
    assert "Grant 'S-1-5-18' 'FullControl'" in script and "Grant 'S-1-5-32-544' 'FullControl'" in script
    assert r"Grant 'NT SERVICE\NightmareCatcher' 'Modify'" in script
    assert r"Grant 'PC\o''brien' 'ReadAndExecute'" in script          # PowerShell-Quoting
    assert "S-1-5-32-545" not in script and "Users" not in script        # nicht alle Nutzer
    assert reset == ["icacls", str(tmp_path / "*"), "/reset", "/T", "/C", "/Q"]
    no_user = sa.acl_commands(tmp_path, "LocalSystem", None)[0][-1]
    assert "ReadAndExecute" not in no_user and "NT SERVICE" not in no_user


def test_install_rotates_ui_key(tmp_path, monkeypatch):
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: False)
    src, exe = _desktop(tmp_path)
    ctx = _ctx(tmp_path, FakeRunner())
    ctx.data_dir.mkdir(parents=True)
    (ctx.data_dir / "ui-key").write_text("alter-schluessel-den-ein-frueherer-nutzer-kennt")
    sa.install(ctx, src, None, source_exe=exe, frozen=True, do_start=False)
    assert not (ctx.data_dir / "ui-key").exists()      # der Dienst legt beim Start einen neuen an


def test_migration_rolls_back_its_own_failure(tmp_path, monkeypatch):
    src, _ = _desktop(tmp_path)
    target = tmp_path / "data"

    def boom(db, target_dir):
        db.replace(db.with_name(db.name + migrate.MOVED_SUFFIX))   # wie _retire, dann Fehler
        raise OSError("Datenträger voll")
    monkeypatch.setattr(migrate, "_retire", boom)
    with pytest.raises(OSError):
        migrate.migrate_into(src, target)
    assert (src / "netdiag.db").exists() and not (src / "netdiag.db.im-dienst").exists()
    assert not (target / "netdiag.db").exists()


def test_firewall_only_private_and_domain(tmp_path):
    add = sa.firewall_commands(tmp_path / "x.exe", 8000)[1]
    assert "profile=private,domain" in add and "localport=8000" in add and "dir=in" in add


def test_install_full_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: FakeSCM_state["running"])
    FakeSCM_state = {"running": False}
    src, exe = _desktop(tmp_path)
    runner, msgs = FakeRunner(), []
    ctx = _ctx(tmp_path, runner, msgs=msgs)
    orig_run = runner.run

    def run(cmd, check=True):
        if cmd[:2] == ["sc", "start"]:
            FakeSCM_state["running"] = True
        return orig_run(cmd, check)
    runner.run = run

    rec = sa.install(ctx, src, r"PC\marc", source_exe=exe, frozen=True)
    installed = tmp_path / "Program Files" / "NightmareCatcher" / "NightmareCatcher-Server.exe"
    assert installed.read_bytes() == b"MZ fake"                       # geschützter Ort
    create = next(c for c in runner.calls if c[:2] == ["sc", "create"])
    assert create[create.index("binPath=") + 1] == subprocess.list2cmdline([str(installed), "--service"])
    assert any(c[0] == "powershell" for c in runner.calls)
    assert any(c[0] == "icacls" and "/reset" in c for c in runner.calls)
    assert any(c[:4] == ["netsh", "advfirewall", "firewall", "add"] for c in runner.calls)
    assert runner.calls[-1][:2] == ["sc", "start"]
    # Daten umgezogen, alte DB stillgelegt
    assert (ctx.data_dir / "netdiag.db").exists() and not (src / "netdiag.db").exists()
    assert rec["source_dir"] == str(src.resolve()) and rec["port"] == 8599
    assert sa.read_record(ctx.data_dir)["account"] == sa.VIRTUAL_ACCOUNT
    assert any("Fertig" in m for m in msgs)


def test_install_refuses_while_desktop_core_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: True)
    src, exe = _desktop(tmp_path)
    runner = FakeRunner()
    with pytest.raises(sa.AdminError) as e:
        sa.install(_ctx(tmp_path, runner), src, None, source_exe=exe, frozen=True)
    assert e.value.code == sa.EXIT_BUSY
    assert runner.calls == []
    assert (src / "netdiag.db").exists()


def test_install_rolls_back_when_sc_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: False)
    src, exe = _desktop(tmp_path)
    runner = FakeRunner(fail_on=lambda c: c[:2] == ["sc", "failure"])
    ctx = _ctx(tmp_path, runner)
    with pytest.raises(sa.AdminError):
        sa.install(ctx, src, None, source_exe=exe, frozen=True)
    assert (src / "netdiag.db").exists()                        # Desktop-DB wieder in Gebrauch
    assert not (src / migrate.NOTE_NAME).exists()
    assert not (ctx.data_dir / "netdiag.db").exists()           # keine veraltete Kopie im Ziel
    assert ["sc", "delete", "NightmareCatcher"] in runner.calls


def test_uninstall_restores_data(tmp_path, monkeypatch):
    state = {"up": False}
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: state["up"])
    src, exe = _desktop(tmp_path)
    runner = FakeRunner()
    ctx = _ctx(tmp_path, runner)
    orig = runner.run

    def run(cmd, check=True):
        if cmd[:2] == ["sc", "start"]:
            state["up"] = True
        return orig(cmd, check)
    runner.run = run
    sa.install(ctx, src, None, source_exe=exe, frozen=True)
    sa.uninstall(ctx)
    assert ["sc", "stop", "NightmareCatcher"] in runner.calls
    assert ["sc", "delete", "NightmareCatcher"] in runner.calls
    assert (src / "netdiag.db").exists() and not (src / "netdiag.db.im-dienst").exists()
    assert not (tmp_path / "Program Files" / "NightmareCatcher" / "NightmareCatcher-Server.exe").exists()
    assert (ctx.data_dir / "netdiag.db").exists()       # Sicherung bleibt
    assert sa.read_record(ctx.data_dir) == {}


def test_main_refuses_without_windows_or_admin(tmp_path, monkeypatch):
    msgs = []
    ctx = _ctx(tmp_path, FakeRunner(), msgs=msgs)
    monkeypatch.setattr(winservice, "is_supported", lambda: False)
    assert sa.main(["status"], ctx) == sa.EXIT_ERROR and "nur unter Windows" in msgs[-1]
    monkeypatch.setattr(winservice, "is_supported", lambda: True)
    monkeypatch.setattr(sa.elevate, "is_admin", lambda: False)
    assert sa.main(["install"], ctx) == sa.EXIT_NOT_ADMIN
    assert sa.main(["status"], ctx) == sa.EXIT_OK          # Status geht ohne Admin


def test_parse_sc_query():
    out = ("SERVICE_NAME: NightmareCatcher\n        TYPE               : 10  WIN32_OWN_PROCESS\n"
           "        STATE              : 4  RUNNING\n")
    assert winservice.parse_sc_query(out, 0) == "running"
    assert winservice.parse_sc_query("", 1060) is None
    assert winservice.parse_sc_query(out.replace("4  RUNNING", "1  STOPPED"), 0) == "stopped"


def test_uninstall_restores_to_recorded_effective_db(tmp_path, monkeypatch):
    state = {"up": False}
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: state["up"])
    src, exe = _desktop(tmp_path)
    other = tmp_path / "anderswo"
    other.mkdir()
    (src / "netdiag.db").replace(other / "custom.db")      # Desktop lief per NETDIAG_CONFIG mit anderer DB
    runner = FakeRunner()
    ctx = _ctx(tmp_path, runner)
    orig = runner.run

    def run(cmd, check=True):
        if cmd[:2] == ["sc", "start"]:
            state["up"] = True
        return orig(cmd, check)
    runner.run = run
    sa.install(ctx, src, None, source_exe=exe, frozen=True, from_db=other / "custom.db")
    assert sa.read_record(ctx.data_dir)["source_db"] == str((other / "custom.db").resolve())
    sa.uninstall(ctx)
    assert (other / "custom.db").exists() and not (other / "custom.db.im-dienst").exists()
    assert not (src / "netdiag.db").exists()


def test_say_survives_non_utf8_console(tmp_path, monkeypatch):
    import io
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
    monkeypatch.setattr(sa.sys, "stdout", out)
    ctx = sa.Ctx(runner=FakeRunner(), data_dir=tmp_path)
    ctx.say("Datenbank übernommen: a → b")          # → gibt es in cp1252 nicht
    assert "a → b" in (tmp_path / sa.ADMIN_LOG).read_text(encoding="utf-8")


def _installed(tmp_path, monkeypatch, **kw):
    state = {"up": False}
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: state["up"])
    src, exe = _desktop(tmp_path)
    runner = FakeRunner()
    ctx = _ctx(tmp_path, runner)
    orig = runner.run

    def run(cmd, check=True):
        if cmd[:2] == ["sc", "start"]:
            state["up"] = True
        elif cmd[:2] == ["sc", "stop"]:
            state["up"] = False
        return orig(cmd, check)
    runner.run = run
    sa.install(ctx, src, None, source_exe=exe, frozen=True, **kw)
    return ctx, src, exe


def test_reinstall_without_migration_keeps_provenance(tmp_path, monkeypatch):
    ctx, src, exe = _installed(tmp_path, monkeypatch)
    first = sa.read_record(ctx.data_dir)
    sa.install(ctx, None, None, account_name="local-system", source_exe=exe, frozen=True)   # WLAN-Ausweg
    rec = sa.read_record(ctx.data_dir)
    assert rec["account"] == "LocalSystem"
    assert rec["source_dir"] == first["source_dir"] and rec["source_db"] == first["source_db"]
    sa.uninstall(ctx)
    assert (src / "netdiag.db").exists()


def test_failed_restore_keeps_record_for_retry(tmp_path, monkeypatch):
    ctx, src, _ = _installed(tmp_path, monkeypatch)

    def broken(*a, **k):
        raise OSError("Laufwerk voll")
    monkeypatch.setattr(migrate, "restore", broken)
    with pytest.raises(sa.AdminError):
        sa.uninstall(ctx)
    assert sa.read_record(ctx.data_dir)["source_dir"] == str(src.resolve())
    monkeypatch.undo()
    monkeypatch.setattr(sa, "port_answers", lambda port, timeout=1.0: False)
    sa.uninstall(ctx)                        # zweiter Versuch: Dienst schon weg, Rückweg klappt
    assert (src / "netdiag.db").exists() and sa.read_record(ctx.data_dir) == {}
