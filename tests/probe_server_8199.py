# -*- coding: utf-8 -*-
# Probe test for bridge server v3.0 on BRIDGE_PORT=8199 (stdlib only).
# Starts server/bridge_server.py as its own subprocess with BRIDGE_DIR set to
# a fresh <staging>\_test_srv_dir and BRIDGE_RESULTS_MAX=5, asserts the
# CONTRACT.md section 1 behaviours, prints PASS/FAIL per check, and always
# terminates only its own subprocess (also on failure). Exit 0 iff all pass.
import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
import time

PORT = 8199
HOST = "127.0.0.1"
STAGING = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(STAGING, "server", "bridge_server.py")
TEST_DIR = os.path.join(STAGING, "_test_srv_dir")

TOKEN = None
CHECKS = []


def check(name, cond, detail=""):
    ok = bool(cond)
    CHECKS.append((name, ok))
    print("%s: %s%s" % ("PASS" if ok else "FAIL", name, (" | " + detail) if detail else ""), flush=True)
    return ok


def req(method, path, body=None, token=True, headers=None, timeout=10):
    global TOKEN
    conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    hdrs = {}
    if token is True:
        if TOKEN:
            hdrs["X-Bridge-Token"] = TOKEN
    elif isinstance(token, str) and token:
        hdrs["X-Bridge-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    try:
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
    finally:
        conn.close()
    obj = None
    if raw:
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            obj = None
    return status, obj, raw


def extension_once(cid, store, make_payload):
    # Fake extension: long-poll /next, then POST /done with make_payload(task).
    try:
        st, obj, raw = req("GET", "/next?wait=15",
                           headers={"X-Bridge-Client": cid}, timeout=20)
        store["next_status"] = st
        store["task"] = obj
        if st == 200 and isinstance(obj, dict) and "id" in obj:
            payload = make_payload(obj)
            st2, obj2, raw2 = req("POST", "/done",
                                  body={"id": obj["id"], "payload": payload},
                                  headers={"X-Bridge-Client": cid}, timeout=10)
            store["done_status"] = st2
    except Exception as e:
        store["error"] = repr(e)


def main():
    global TOKEN
    if os.path.isdir(TEST_DIR):
        shutil.rmtree(TEST_DIR)
    os.makedirs(TEST_DIR, exist_ok=True)

    env = dict(os.environ)
    env["BRIDGE_PORT"] = str(PORT)
    env["BRIDGE_DIR"] = TEST_DIR
    env["BRIDGE_RESULTS_MAX"] = "5"

    proc = None
    try:
        proc = subprocess.Popen(
            [sys.executable, SERVER], env=env, cwd=os.path.join(STAGING, "server"),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

        # Wait until the server answers /handshake (or dies).
        ready = False
        deadline = time.time() + 8
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                st, obj, raw = req("GET", "/handshake", token=False, timeout=2)
                if st == 200 and isinstance(obj, dict) and obj.get("token"):
                    TOKEN = obj["token"]
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(0.1)
        check("server starts on 8199", ready,
              "poll=%s" % proc.poll() if not ready else "")
        if not ready:
            raise RuntimeError("server did not become ready")

        # Handshake: no token needed, version 3.0.
        st, obj, raw = req("GET", "/handshake", token=False, timeout=5)
        if st == 200 and isinstance(obj, dict) and obj.get("token"):
            TOKEN = obj["token"]
        check("handshake version 3.0",
              st == 200 and isinstance(obj, dict) and obj.get("version") == "3.0" and bool(obj.get("token")),
              "status=%s version=%s" % (st, obj.get("version") if isinstance(obj, dict) else None))

        # 401 without token.
        st, obj, raw = req("GET", "/status", token=False, timeout=5)
        check("401 without token", st == 401, "status=%s" % st)

        # Bad Host -> 403 (even with a valid token; host checked first).
        st, obj, raw = req("GET", "/status", token=True,
                           headers={"Host": "evil.example:%d" % PORT}, timeout=5)
        check("bad Host -> 403", st == 403, "status=%s" % st)

        # /health ok.
        st, obj, raw = req("GET", "/health", timeout=5)
        check("/health ok",
              st == 200 and isinstance(obj, dict) and obj.get("ok") is True
              and obj.get("version") == "3.0"
              and "queued" in obj and "inflight" in obj and "done" in obj
              and isinstance(obj.get("clients"), dict),
              "status=%s obj=%s" % (st, obj))

        # Long-poll /next?wait=15 wakes within 400ms after a queued task.
        box = {}

        def _next_wait():
            try:
                st2, obj2, raw2 = req("GET", "/next?wait=15",
                                      headers={"X-Bridge-Client": "probe1",
                                               "X-Bridge-Version": "0.5.0"},
                                      timeout=20)
                box["status"] = st2
                box["obj"] = obj2
                box["raw"] = raw2
            except Exception as e:
                box["error"] = repr(e)
            box["t"] = time.time()

        th = threading.Thread(target=_next_wait, daemon=True)
        th.start()
        time.sleep(0.6)  # let the waiter enter the Condition wait
        t0 = time.time()
        st_q, obj_q, raw_q = req("POST", "/queue",
                                 body={"op": "ping", "client": "probe1"}, timeout=5)
        tid_q = obj_q.get("id") if isinstance(obj_q, dict) else None
        th.join(timeout=5)
        elapsed = box.get("t", t0 + 999.0) - t0
        task_obj = box.get("obj") if isinstance(box.get("obj"), dict) else {}
        check("long-poll /next?wait=15 wakes <400ms after enqueue",
              (not th.is_alive()) and box.get("status") == 200
              and task_obj.get("id") == tid_q and tid_q is not None
              and "client" not in task_obj and elapsed < 0.4,
              "elapsed_ms=%d status=%s task_id=%s queue_id=%s err=%s"
              % (int(elapsed * 1000), box.get("status"), task_obj.get("id"),
                 tid_q, box.get("error")))

        # /call roundtrip returns the payload object itself.
        store = {}
        th = threading.Thread(
            target=extension_once,
            args=("probe1", store,
                  lambda task: {"ok": True, "op": task.get("op"),
                                "echo": task.get("echo")}),
            daemon=True)
        th.start()
        time.sleep(0.3)
        st, obj, raw = req("POST", "/call",
                           body={"op": "echo-call", "echo": "hello", "timeout": 10},
                           timeout=15)
        th.join(timeout=5)
        check("/call roundtrip returns payload",
              st == 200 and isinstance(obj, dict) and obj.get("ok") is True
              and obj.get("echo") == "hello" and obj.get("op") == "echo-call",
              "status=%s obj=%s ext_task=%s" % (st, obj, store.get("task")))

        # /result/<id>?wait blocks, then returns once /done lands.
        st_q, obj_q, raw_q = req("POST", "/queue",
                                 body={"op": "ping", "client": "probe1"}, timeout=5)
        tid_r = obj_q.get("id") if isinstance(obj_q, dict) else None
        rbox = {}

        def _result_wait():
            try:
                st2, obj2, raw2 = req("GET", "/result/%s?wait=10" % tid_r, timeout=15)
                rbox["status"] = st2
                rbox["obj"] = obj2
            except Exception as e:
                rbox["error"] = repr(e)
            rbox["t"] = time.time()

        t_res = time.time()
        th_res = threading.Thread(target=_result_wait, daemon=True)
        th_res.start()
        time.sleep(0.5)
        was_alive = th_res.is_alive()
        store = {}
        th_ext = threading.Thread(
            target=extension_once,
            args=("probe1", store,
                  lambda task: {"ok": True, "via": "result-wait"}),
            daemon=True)
        th_ext.start()
        th_ext.join(timeout=5)
        th_res.join(timeout=5)
        elapsed = rbox.get("t", t_res + 999.0) - t_res
        robj = rbox.get("obj") if isinstance(rbox.get("obj"), dict) else {}
        check("/result/<id>?wait blocks then returns",
              was_alive and (not th_res.is_alive())
              and rbox.get("status") == 200 and robj.get("via") == "result-wait"
              and elapsed >= 0.4,
              "was_alive=%s elapsed_ms=%d status=%s obj=%s err=%s"
              % (was_alive, int(elapsed * 1000), rbox.get("status"), robj,
                 rbox.get("error")))

        # Legacy /queue + /result works without wait (and /next without wait).
        st_q, obj_q, raw_q = req("POST", "/queue", body={"op": "legacy"}, timeout=5)
        tid_l = obj_q.get("id") if isinstance(obj_q, dict) else None
        st_n, obj_n, raw_n = req("GET", "/next", timeout=5)
        st_d, obj_d, raw_d = req("POST", "/done",
                                 body={"id": tid_l,
                                       "payload": {"ok": True, "legacy": True}},
                                 timeout=5)
        st_r, obj_r, raw_r = req("GET", "/result/%s" % tid_l, timeout=5)
        check("legacy /queue + /result works without wait",
              st_q == 200 and st_n == 200 and isinstance(obj_n, dict)
              and obj_n.get("id") == tid_l and st_d == 200
              and st_r == 200 and isinstance(obj_r, dict)
              and obj_r.get("legacy") is True,
              "queue=%s next=%s done=%s result=%s tid=%s"
              % (st_q, st_n, st_d, st_r, tid_l))

        # Missing /result without wait -> 404 immediately.
        st, obj, raw = req("GET", "/result/987654", timeout=5)
        check("missing /result without wait -> 404", st == 404, "status=%s" % st)

        # /clients shows tabs recorded from top-level payload['tabs'] on /done.
        st_q, obj_q, raw_q = req("POST", "/queue",
                                 body={"op": "ping", "client": "fake1"}, timeout=5)
        tid_c = obj_q.get("id") if isinstance(obj_q, dict) else None
        st_n, obj_n, raw_n = req("GET", "/next",
                                 headers={"X-Bridge-Client": "fake1",
                                          "X-Bridge-Version": "0.5.0"},
                                 timeout=5)
        st_d, obj_d, raw_d = req(
            "POST", "/done",
            body={"id": tid_c,
                  "payload": {"ok": True,
                              "tabs": [{"id": 1, "url": "https://x",
                                        "title": "t"}],
                              "version": "0.5.0"}},
            headers={"X-Bridge-Client": "fake1"}, timeout=5)
        st_c, obj_c, raw_c = req("GET", "/clients", timeout=5)
        entry = {}
        if isinstance(obj_c, dict) and isinstance(obj_c.get("clients"), dict):
            entry = obj_c["clients"].get("fake1") or {}
        check("/clients shows tabs after fake /done (top-level payload tabs)",
              st_d == 200 and st_c == 200
              and "https://x" in (entry.get("tabs") or [])
              and entry.get("count") == 1,
              "done_status=%s entry=%s" % (st_d, entry))

        # /status carries version + uptime.
        st, obj, raw = req("GET", "/status", timeout=5)
        check("/status version+uptime",
              st == 200 and isinstance(obj, dict) and obj.get("version") == "3.0"
              and isinstance(obj.get("uptime_s"), (int, float))
              and "queued" in obj and "done" in obj and "clients" in obj,
              "status=%s obj=%s" % (st, obj))

        # Pruning: RESULTS_MAX=5 keeps <=5, newest kept, oldest dropped.
        for i in range(8):
            req("POST", "/done",
                body={"id": 9000 + i, "payload": {"ok": True, "prune": i}},
                headers={"X-Bridge-Client": "probe1"}, timeout=5)
        st, obj, raw = req("GET", "/status", timeout=5)
        done_n = obj.get("done") if isinstance(obj, dict) else None
        check("pruning with RESULTS_MAX=5 keeps <=5",
              st == 200 and isinstance(done_n, int) and done_n <= 5,
              "done=%s" % done_n)
        st_new, obj_new, raw_new = req("GET", "/result/9007", timeout=5)
        st_old, obj_old, raw_old = req("GET", "/result/9000", timeout=5)
        check("pruning keeps newest, drops oldest",
              st_new == 200 and isinstance(obj_new, dict)
              and obj_new.get("prune") == 7 and st_old == 404,
              "newest_status=%s obj=%s oldest_status=%s"
              % (st_new, obj_new, st_old))

        # /next?wait timeout -> 204 empty body (queue is empty at this point).
        t0 = time.time()
        st, obj, raw = req("GET", "/next?wait=1",
                           headers={"X-Bridge-Client": "probe1"}, timeout=5)
        elapsed = time.time() - t0
        check("/next?wait timeout -> 204",
              st == 204 and not raw and 0.9 <= elapsed < 3.0,
              "status=%s elapsed_ms=%d body_len=%d" % (st, int(elapsed * 1000), len(raw or b"")))

        # /call with no extension answering -> 504 timeout (left queued; last).
        st, obj, raw = req("POST", "/call",
                           body={"op": "never-answered", "timeout": 1}, timeout=5)
        check("/call timeout -> 504",
              st == 504 and isinstance(obj, dict) and obj.get("ok") is False
              and obj.get("error") == "timeout"
              and isinstance(obj.get("id"), int),
              "status=%s obj=%s" % (st, obj))

    except Exception as e:
        check("probe completed without exception", False, repr(e))
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass

    passed = sum(1 for name, ok in CHECKS if ok)
    failed = len(CHECKS) - passed
    print("TOTAL: %d PASS, %d FAIL" % (passed, failed), flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
