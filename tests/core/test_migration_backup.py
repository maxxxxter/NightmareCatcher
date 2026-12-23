"""Vor einer Migration wird eine bestehende Datenbank gesichert (P10)."""
import sqlite3


def test_backup_before_migration(tmp_path):
    from nc import db
    path = tmp_path / "netdiag.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE altdaten (id INTEGER PRIMARY KEY, ts REAL)")
    c.execute("INSERT INTO altdaten (ts) VALUES (1.0)")
    c.commit()
    c.close()
    db.init(str(path))
    db.close()
    backup = tmp_path / "netdiag.db.v0-backup"
    assert backup.exists()
    b = sqlite3.connect(backup)
    assert b.execute("SELECT COUNT(*) FROM altdaten").fetchone()[0] == 1
    assert b.execute("PRAGMA user_version").fetchone()[0] == 0
    b.close()


def test_no_backup_for_new_database(tmp_path):
    from nc import db
    db.init(str(tmp_path / "neu.db"))
    db.close()
    assert not list(tmp_path.glob("*-backup"))
