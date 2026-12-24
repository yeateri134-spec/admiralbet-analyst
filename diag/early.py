"""Fresh app again and again; around the first automatic job (15 s after the start) press backup while pages are read."""
import os, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
EXE = os.path.abspath("backend/dist/aba-backend/aba-backend.exe"); port, secs = int(sys.argv[1]), float(sys.argv[2]); end = time.time() + secs; n = bad = starts = 0
import http.client
_t = threading.local()
def call(p, m="GET", t=30):
    for again in (1, 0):
        c = getattr(_t, "c", None)
        if c is None: c = _t.c = http.client.HTTPConnection("127.0.0.1", port, timeout=t)
        try:
            c.request(m, p, body=b"" if m == "POST" else None); r = c.getresponse(); d = r.read()
            if r.status != 200: raise RuntimeError("HTTP %d" % r.status)
            return d
        except RuntimeError: raise
        except Exception:
            c.close(); _t.c = None
            if m == "POST" or not again: raise
while time.time() < end:
    d = tempfile.mkdtemp(); starts += 1; err = open(os.path.join(d, "err.txt"), "w+", encoding="utf-8")
    p = subprocess.Popen([EXE, "--port", str(port), "--data-dir", d], stdin=subprocess.PIPE, stderr=err, stdout=err)
    for _ in range(300):
        try: call("/api/health", t=1); break
        except Exception: time.sleep(.1)
    t0 = time.time(); time.sleep(11); stop = threading.Event()
    def reads(us):
        while not stop.is_set():
            for u in us:
                try: call(u, t=20)
                except Exception: pass
            time.sleep(.02)
    rs = [threading.Thread(target=reads, args=(u,), daemon=True) for u in (["/api/system/info", "/api/system/backups"], ["/api/settings", "/api/dashboard", "/api/automation"], ["/api/system/backups"])]; [r.start() for r in rs]
    while time.time() - t0 < 20:
        t = time.time(); n += 1
        try: call("/api/system/backups", "POST")
        except Exception as e:
            bad += 1; print("port %d %.1fs after start: %s after %.1fs" % (port, t - t0, repr(e)[:160], time.time() - t), flush=True)
        if time.time() - t > 3: print("port %d %.1fs after start: SLOW %.1fs" % (port, t - t0, time.time() - t), flush=True)
        time.sleep(.03)
    stop.set(); p.kill(); p.wait(); err.seek(0); txt = err.read()
    if "Timeout (" in txt:
        ls = txt.splitlines(); k = next(i for i, l in enumerate(ls) if "Timeout (" in l)
        print("DUMPS %d" % txt.count("Timeout ("), flush=True); print("\n".join("   " + l for l in ls[k:k + 170] if "site-packages" not in l and "uvicorn" not in l and "starlette" not in l and "asyncio" not in l), flush=True)
print("port", port, "starts", starts, "backups", n, "bad", bad, flush=True)
