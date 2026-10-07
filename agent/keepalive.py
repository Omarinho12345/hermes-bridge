# -*- coding: utf-8 -*-
# keepalive.py — pokes the Hermes Bridge so its MV3 service worker stays warm.
# Lives in bridge-oss/agent (persistent location; scratch gets pruned).
# Run detached:  powershell Start-Process -WindowStyle Hidden python -ArgumentList "...\keepalive.py"
import sys, time, datetime

sys.path.insert(0, r"C:/Users/omaro/Downloads/bridge-oss/agent")
import hands

LOG = r"C:/Users/omaro/Downloads/bridge-oss/agent/keepalive.log"

def log(line):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%H:%M:%S ") + line + "\n")
    except Exception:
        pass

log("keepalive started")
while True:
    try:
        p = hands.ping()
        log("ping ok (v%s, %d tabs)" % (p.get("version"), len(p.get("tabs", []))))
    except Exception as e:
        log("ping miss: %s" % repr(e)[:120])
    time.sleep(15)
