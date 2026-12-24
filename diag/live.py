import json, sys, time, urllib.request, urllib.error
b = sys.argv[1]; end = time.time() + 75; t0 = time.time(); rows = []
def call(p, m="GET"):
    t = time.time(); r = urllib.request.Request(b + p, method=m, data=b"" if m == "POST" else None)
    try:
        with urllib.request.urlopen(r, timeout=90) as f: j = json.loads(f.read()); c = 200
    except urllib.error.HTTPError as e: j = e.read().decode()[:200]; c = e.code
    return c, time.time() - t, j
while time.time() < end:
    c, d, j = call("/api/system/backups", "POST")
    if c != 200 or d > 1.0:
        print("%.0fs backup: %s %.1fs %s" % (time.time() - t0, c, d, j if c != 200 else ""), flush=True)
    rows.append(d); time.sleep(0.1)
print("backups", len(rows), "slowest %.1fs" % max(rows))
