import sys, tempfile, threading, time, collections, traceback
from pathlib import Path
from app.db import Database
from app.core import backup
mode, secs = sys.argv[1], float(sys.argv[2])
d = Path(tempfile.mkdtemp(dir=sys.argv[3])); db = Database(d / "a.sqlite3"); stop = time.time() + secs
errs = collections.Counter(); slow = []; werr = collections.Counter(); n = [0, 0]; first = {}
db.execute("CREATE TABLE q(id INTEGER PRIMARY KEY, x TEXT)")
def writer(k):
    while time.time() < stop:
        try:
            if mode == "tx":
                with db.tx() as c:
                    for i in range(50): c.execute("INSERT INTO q(x) VALUES(?)", ("y" * 200,))
                    time.sleep(0.002)
            else:
                db.execute("INSERT INTO q(x) VALUES(?)", ("y" * 200,)); db.query("SELECT COUNT(*) c FROM q")
            n[0] += 1
        except Exception as e:
            werr[f"{type(e).__name__}: {e}"] += 1; first.setdefault("w:" + str(e), traceback.format_exc())
ts = [threading.Thread(target=writer, args=(k,), daemon=True) for k in range(3)]
[t.start() for t in ts]
while time.time() < stop:
    t = time.time()
    try: backup.create_backup(db._conn, "s"); n[1] += 1
    except Exception as e:
        errs[f"{type(e).__name__}: {e}"] += 1; first.setdefault("b:" + str(e), traceback.format_exc())
    slow.append(time.time() - t)
print(mode, "writes", n[0], "backups", n[1], "backup errors", dict(errs), "write errors", dict(werr), "slowest backup %.1fs" % max(slow))
for k, v in list(first.items())[:3]: print(k, "\n", v[-700:])
