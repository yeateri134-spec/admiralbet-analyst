import sys, threading, time, traceback
import app.core.backup as b, app.db as dbm
real = b.create_backup
def watched(conn, reason="manual"):
    done = threading.Event(); me = threading.get_ident()
    def look():
        if done.wait(4): return
        for i in range(3):
            fr = sys._current_frames(); db = dbm.get_db(); got = db._lock.acquire(timeout=.5)
            if got: db._lock.release()
            print("HANG %ds: in_transaction=%s lock free=%s" % (4 + i * 5, conn.in_transaction, got), flush=True)
            for t in threading.enumerate():
                f = fr.get(t.ident)
                st = [x for x in traceback.extract_stack(f)] if f else []
                app = [f"{x.filename.replace(chr(92), '/').split('/')[-1]}:{x.lineno} {x.name}" for x in st if "app" in x.filename and "diag" not in x.filename or x is st[-1]]
                if "backup" in " ".join(app) or any(".py" in a and "threading" not in a and "thread.py" not in a and "selectors" not in a and "base_events" not in a for a in app): print("   ", "BACKUP" if t.ident == me else t.name, " < ".join(reversed(app[-6:])), flush=True)
            if done.wait(5): print("HANG ended", flush=True); return
    threading.Thread(target=look, daemon=True).start()
    try: return real(conn, reason)
    finally: done.set()
b.create_backup = watched
import uvicorn
uvicorn.run("app.api.main:app", port=int(sys.argv[1]), log_level="error")
