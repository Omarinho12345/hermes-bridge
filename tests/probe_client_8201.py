# -*- coding: utf-8 -*-
# probe_client_8201.py — self-test for agent/hands.py + agent/bridge.py (v0.5.0)
# against tests/fake_bridge_8201.py on 127.0.0.1:8201. NO live bridge traffic.
# Spawns the fake server, runs library + CLI checks, restores the staging
# bridge_token.txt, stops the fake server. Exit 0 iff all checks pass.
import json, os, re, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT = os.path.join(HERE, "..", "agent")
FAKE = os.path.join(HERE, "fake_bridge_8201.py")
LOGFILE = os.path.join(HERE, "fake_bridge_8201_tasks.jsonl")
BRIDGE_PY = os.path.join(AGENT, "bridge.py")
TOKEN_FILE = os.path.join(AGENT, "bridge_token.txt")
URL = "http://127.0.0.1:8201"

CHECKS = []


def check(name, cond, detail=""):
    CHECKS.append((name, bool(cond)))
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, detail if not cond else ""))


def read_log():
    try:
        with open(LOGFILE, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    except Exception:
        return []


def tasks_since(mark):
    return read_log()[mark:]


def find(entries, pred):
    for i, e in enumerate(entries):
        if pred(e.get("task") or {}):
            return i, e
    return -1, None


def run_cli(args, env):
    return subprocess.run([sys.executable, BRIDGE_PY] + args, cwd=AGENT, env=env,
                          capture_output=True, text=True, timeout=60)


def main():
    # Backup token file (staging agent dir); restored in finally.
    backup = None
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "rb") as f:
            backup = f.read()
    env = dict(os.environ)
    env["BRIDGE_URL"] = URL
    os.environ["BRIDGE_URL"] = URL  # before importing hands
    sys.path.insert(0, AGENT)
    import hands

    if os.path.exists(LOGFILE):
        os.remove(LOGFILE)
    proc = subprocess.Popen([sys.executable, FAKE], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    shot_path = os.path.join(tempfile.gettempdir(), "probe_client_8201_shot.jpg")
    try:
        ready = False
        for _ in range(50):
            if proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(URL + "/handshake", timeout=1)
                ready = True
                break
            except Exception:
                time.sleep(0.1)
        check("fake server ready on 8201", ready)
        if not ready:
            return 1

        # 1. ping via hands.run (blocks on POST /call)
        p = hands.run({"op": "ping"})
        check("hands.run ping", isinstance(p, dict) and p.get("ok") is True
              and p.get("version") == "0.5.0" and len(p.get("tabs") or []) == 2
              and (p.get("tabs") or [{}])[0].get("id") == 99
              and (p.get("tabs") or [{}])[0].get("active") is True, repr(p)[:200])

        # 2. 401 -> auto re-handshake + token rewrite + retry once
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write("BADTOKEN8201")
        p = hands.run({"op": "ping"})
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            tok = f.read().strip()
        check("401 re-handshake rewrites token", p.get("ok") is True and tok == "testtoken8201",
              "tok=%r payload=%r" % (tok, p)[:200])

        # 3. call() fallback to legacy queue+wait on 404 from /call
        mark = len(read_log())
        p = hands.call({"op": "ping", "_force_legacy": True})
        ents = tasks_since(mark)
        qi, _qe = find(ents, lambda t: t.get("op") == "ping")
        paths = [e.get("path") for e in ents]
        check("call fallback queue+wait on 404", p.get("ok") is True
              and "/queue" in paths and "/call" in paths, "paths=%s p=%r" % (paths, p)[:200])

        # 3b. 504 from /call -> TimeoutError
        try:
            hands.call({"op": "ping", "_force_504": True}, timeout=2)
            check("call 504 raises TimeoutError", False, "no exception")
        except TimeoutError:
            check("call 504 raises TimeoutError", True)

        # 4. shot(): fake returns unknown op shot -> legacy captureScreenshot
        mark = len(read_log())
        data = hands.shot(99, path=shot_path)
        ents = tasks_since(mark)
        si, _se = find(ents, lambda t: t.get("op") == "shot" and t.get("tabId") == 99)
        ci, ce = find(ents, lambda t: t.get("op") == "cdp"
                      and t.get("method") == "Page.captureScreenshot")
        on_disk = None
        if os.path.exists(shot_path):
            with open(shot_path, "rb") as f:
                on_disk = f.read()
        check("shot fallback on unknown op", data == b"FAKEJPEG8201"
              and on_disk == b"FAKEJPEG8201" and 0 <= si < ci,
              "data=%r si=%d ci=%d" % (data, si, ci))

        # 5. js(): int tab uses eval op; tabId 555 forces evalId fallback; str tab uses cdp
        mark = len(read_log())
        v = hands.js(99, "1+1")
        ents = tasks_since(mark)
        _i, e = find(ents, lambda t: t.get("op") == "eval" and t.get("expression") == "1+1")
        check("js int tab -> eval tabId", v == 2 and e is not None
              and (e.get("task") or {}).get("tabId") == 99, "v=%r e=%r" % (v, e))

        mark = len(read_log())
        v = hands.js(555, "1+1")
        ents = tasks_since(mark)
        ei, _ee = find(ents, lambda t: t.get("op") == "eval" and t.get("tabId") == 555)
        di, de = find(ents, lambda t: t.get("op") == "evalId" and t.get("tabId") == 555)
        check("js evalId fallback on unknown op", v == 2 and 0 <= ei < di,
              "v=%r ei=%d di=%d" % (v, ei, di))

        mark = len(read_log())
        v = hands.js("*://example.com/*", "1+1")
        ents = tasks_since(mark)
        _i, e = find(ents, lambda t: t.get("op") == "cdp" and t.get("method") == "Runtime.evaluate")
        t = (e or {}).get("task") or {}
        check("js str tab -> raw cdp tabMatch", v == 2
              and t.get("tabMatch") == "*://example.com/*" and "tabId" not in t,
              "v=%r task=%r" % (v, t))

        # 6. CLI: --tab 42 becomes tabId:42
        mark = len(read_log())
        r = run_cli(["eval", "1+1", "--tab", "42"], env)
        ents = tasks_since(mark)
        _i, e = find(ents, lambda t: t.get("op") == "eval")
        t = (e or {}).get("task") or {}
        check("CLI eval --tab 42 -> tabId:42", r.returncode == 0 and "2" in r.stdout
              and re.search(r"\[\d+ ms\]", r.stdout) is not None
              and t.get("tabId") == 42 and "tabMatch" not in t,
              "rc=%s out=%r err=%r task=%r" % (r.returncode, r.stdout[:200], r.stderr[:200], t))

        # 7. CLI: default tab = active tab from ping (99), never *://*/*
        mark = len(read_log())
        r = run_cli(["eval", "1+1"], env)
        ents = tasks_since(mark)
        _i, e = find(ents, lambda t: t.get("op") == "eval")
        t = (e or {}).get("task") or {}
        _pi, _pe = find(ents, lambda tt: tt.get("op") == "ping")
        check("CLI default tab resolves via ping active", r.returncode == 0
              and _pi >= 0 and t.get("tabId") == 99 and "tabMatch" not in t,
              "rc=%s task=%r out=%r" % (r.returncode, t, r.stdout[:200]))

        # 8. CLI: click --hand uses gesture with tabId
        mark = len(read_log())
        r = run_cli(["click", "0", "--hand", "--tab", "42"], env)
        ents = tasks_since(mark)
        _i, e = find(ents, lambda t: t.get("op") == "gesture")
        t = (e or {}).get("task") or {}
        check("CLI click --hand gesture tabId", r.returncode == 0
              and "HAND CLICK" in r.stdout and t.get("tabId") == 42
              and bool(t.get("path")), "rc=%s out=%r taskkeys=%s" % (r.returncode, r.stdout[:200], list(t)))

        # 9. CLI smoke: tabs / health / wait(--text --tab)
        r = run_cli(["tabs"], env)
        check("CLI tabs", r.returncode == 0 and "99" in r.stdout and "*" in r.stdout,
              "rc=%s out=%r" % (r.returncode, r.stdout[:200]))
        r = run_cli(["health"], env)
        check("CLI health", r.returncode == 0 and '"ok": true' in r.stdout,
              "rc=%s out=%r" % (r.returncode, r.stdout[:200]))
        mark = len(read_log())
        r = run_cli(["wait", "--text", "Example", "--tab", "42"], env)
        ents = tasks_since(mark)
        _i, e = find(ents, lambda t: t.get("op") == "wait")
        t = (e or {}).get("task") or {}
        check("CLI wait --text --tab", r.returncode == 0 and "WAIT:" in r.stdout
              and "met: True" in r.stdout and t.get("kind") == "text"
              and t.get("value") == "Example" and t.get("tabId") == 42,
              "rc=%s out=%r task=%r" % (r.returncode, r.stdout[:200], t))

        # 10. CLI failure exit code 1 (bad --tab value)
        r = run_cli(["eval", "1+1", "--tab", "notanint"], env)
        check("CLI bad --tab exits 1", r.returncode == 1 and "ERROR:" in r.stdout,
              "rc=%s out=%r" % (r.returncode, r.stdout[:200]))
    finally:
        # Restore token file, stop fake server, drop probe screenshot.
        try:
            if backup is None:
                if os.path.exists(TOKEN_FILE):
                    os.remove(TOKEN_FILE)
            else:
                with open(TOKEN_FILE, "wb") as f:
                    f.write(backup)
        except Exception:
            pass
        try:
            if os.path.exists(shot_path):
                os.remove(shot_path)
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    passed = sum(1 for _n, ok in CHECKS if ok)
    print("%d/%d checks passed" % (passed, len(CHECKS)))
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
