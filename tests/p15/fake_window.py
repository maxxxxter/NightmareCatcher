"""Ersatz für den Fenster-Prozess in Tests: verhält sich je nach FAKE_MODE wie window.main()."""
import json
import os
import sys
import time

mode = os.environ.get("FAKE_MODE", "ready")
log = os.environ.get("FAKE_LOG")
hello = sys.stdin.readline()
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "hello": json.loads(hello)}) + "\n")
if mode == "ready":
    print("ready", flush=True)
    for line in sys.stdin:
        if log:
            with open(log, "a", encoding="utf-8") as f:
                f.write(line)
        if json.loads(line).get("cmd") == "quit":
            break
elif mode == "fail":
    print("fail no_webview2", flush=True)
elif mode == "exit":
    sys.exit(3)
elif mode == "wait_quit":
    for line in sys.stdin:           # erst nach quit beenden, nie "ready"
        if json.loads(line).get("cmd") == "quit":
            break
elif mode == "hang":
    time.sleep(30)
