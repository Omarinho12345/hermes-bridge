"""Quickstart: verify the whole bridge chain in one command.

  1. start the server:   python server/bridge_server.py
  2. load the extension: chrome://extensions -> Developer mode -> Load unpacked -> extension/
  3. run:                python examples/quickstart.py
"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))

from hands import run  # noqa: E402

r = run({"op": "ping"}, 20) or {}
print("bridge version:", r.get("version"))
tabs = r.get("tabs") or []
print("open tabs:", len(tabs))
for t in tabs[:8]:
    print("  -", (t.get("url") or "")[:110])

print()
print("Now try the verbs:")
print('  python agent/bridge.py open "https://www.google.com/search?q=stopwatch"')
print('  python agent/bridge.py look "*://www.google.com/*"')
print('  python agent/bridge.py shot demo.jpg')
