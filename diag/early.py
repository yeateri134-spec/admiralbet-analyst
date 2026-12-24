"""Fresh app again and again; around the first automatic job (15 s after the start) press backup while pages are read."""
import os, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
port, secs = int(sys.argv[1]), float(sys.argv[2]); end = time.time() + secs; n = bad = starts = 0
def call(p, m="GET", t=30):
    with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{p}", method=m, data=b"" if m == "POST" else None), timeout=t) as f: return f.read()
while time.time() < end:
    d = tempfile.mkdtemp(); starts += 1; err = open(os.path.join(d, "err.txt"), "w+", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "diag/boot.py", str(port)], env={**os.environ, "ABA_DATA_DIR": d, "ABA_DB_PATH": os.path.join(d, "a.sqlite3"), "PYTHONPATH": os.path.abspath("backend"), "PYTHONUTF8": "1"}, stderr=err, stdout=err)
    for _ in range(300):
        try: call("/api/health", t=1); break
        except Exception: time.sleep(.1)
    t0 = time.time(); time.sleep(12.5); stop = threading.Event()
    def reads(us):
        while not stop.is_set():
            for u in us:
                try: call(u, t=20)
                except Exception: pass
            time.sleep(.02)
    rs = [threading.Thread(target=reads, args=(u,), daemon=True) for u in (["/api/system/info", "/api/system/backups"], ["/api/settings", "/api/dashboard", "/api/automation"], ["/api/system/backups"])]; [r.start() for r in rs]
    while time.time() - t0 < 19:
        t = time.time(); n += 1
        try: call("/api/system/backups", "POST")
        except Exception as e:
            bad += 1; print("port %d %.1fs after start: %s after %.1fs" % (port, t - t0, type(e).__name__, time.time() - t), flush=True)
        if time.time() - t > 3: print("port %d %.1fs after start: SLOW %.1fs" % (port, t - t0, time.time() - t), flush=True)
        time.sleep(.03)
    stop.set(); p.kill(); p.wait(); err.seek(0); txt = err.read()
    if "HANG" in txt: print("\n".join([l for l in txt.splitlines() if l.startswith(("HANG", "    "))][:45]), flush=True)
print("port", port, "starts", starts, "backups", n, "bad", bad, flush=True)
