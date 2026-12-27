"""Server im Werkszustand (Stufe 1, Assistent offen) für Browser-Test und Bilder (P15).

    python tests/p15/_serve.py <db-pfad> [port] [--desktop]

Gibt als erste Zeile "SESSION <wert>" aus (Cookie nc_session). Mit --desktop meldet sich
ein Launcher an wie im Desktop-Programm (Menü „Im Browser öffnen“), ohne etwas zu öffnen.
"""
import os
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[2])
sys.path[:0] = [ROOT + "/server", ROOT + "/common"]
os.environ["NETDIAG_CONFIG"] = "/nonexistent.yaml"
os.environ["NC_NO_LOOPS"] = "1"
args = [a for a in sys.argv[1:] if not a.startswith("--")]
from nc import db
from nc.core.config import Config
from nc.settings import store

db.init(args[0])
store.seed_from_bootstrap(Config())
if "--desktop" in sys.argv:
    from nc.desktop.launcher import UiLauncher
    opened = []
    UiLauncher(lambda: "http://127.0.0.1/session/start", open_browser=lambda u: print("BROWSER", u, flush=True))
from nc.core import session
print(f"SESSION {session.issue_session()}", flush=True)
import uvicorn
from nc.app import create_app

app = create_app(start_loops=False, init_db=False)
uvicorn.run(app, host="127.0.0.1", port=int(args[1]) if len(args) > 1 else 8766, log_level="warning")
