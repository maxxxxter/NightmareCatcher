"""Startet ``agent/agent.py`` im CLI-Betrieb (``python agent.py config.yaml``) mit drei
Anpassungen, die im Linux-Container nötig sind:

- ``--mac``: feste MAC statt ``uuid.getnode()`` (beide Agenten laufen auf demselben
  Rechner und hätten sonst dieselbe MAC; der simulierte Controller kennt diese MACs),
- ``--wlan-json``: WLAN-Werte statt ``netsh wlan show interfaces`` (gibt es nur unter
  Windows); ohne Angabe meldet der Agent wie ein Kabel-PC,
- ``--outbox``: Zwischenspeicher im Temp-Ordner statt neben ``agent.py``.

Ping und Traceroute laufen unverändert über die System-Kommandos; die Gesamtprobe
legt dafür die Attrappen aus ``tests/e2e/fakes/bin`` vorne in den PATH.

    python tests/e2e/fakes/run_agent.py --agent-dir agent --mac 02:..:a1 --outbox x.db config.yaml
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent-dir", required=True)
    ap.add_argument("--mac")
    ap.add_argument("--wlan-json")
    ap.add_argument("--outbox", required=True)
    ap.add_argument("config")
    args = ap.parse_args()

    agent_dir = Path(args.agent_dir).resolve()
    sys.path.insert(0, str(agent_dir))
    os.chdir(agent_dir.parent)
    if args.mac:
        node = int(args.mac.replace(":", ""), 16)
        uuid.getnode = lambda: node  # type: ignore[assignment]

    import agent  # noqa: E402 - erst nach dem Pfad

    agent.OUTBOX_PATH = Path(args.outbox)
    if args.wlan_json:
        wlan = json.loads(args.wlan_json)
        agent.get_wlan_info = lambda: dict(wlan)
    sys.argv = [str(agent_dir / "agent.py"), args.config]
    agent.main()


if __name__ == "__main__":
    main()
