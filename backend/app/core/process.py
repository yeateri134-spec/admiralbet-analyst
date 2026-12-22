"""The life of the engine process: ends with the shell that started it, and can always be ended.

Windows: a thread that waits in a read on the stdin pipe blocks every later check of that handle. Compiled packages make
that check while they load, so the process would hang inside an import and could not even exit normally (found by the
Windows installer QA). The pipe is therefore looked at, never waited on, and a forced end does not run library clean-up."""
from __future__ import annotations

import faulthandler
import os
import signal
import sys
import threading
import time
from typing import Callable

POLL_S = 0.25
_ERROR_BROKEN_PIPE = 109


def _until_closed() -> None:
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k.PeekNamedPipe.restype = wintypes.BOOL
        h, n = msvcrt.get_osfhandle(0), wintypes.DWORD()
        while k.PeekNamedPipe(h, None, 0, None, ctypes.byref(n), None):
            if n.value:
                os.read(0, n.value)
            time.sleep(POLL_S)
        if ctypes.get_last_error() == _ERROR_BROKEN_PIPE:
            return
    while os.read(0, 4096):              # not a Windows pipe: waiting is harmless
        pass


def when_shell_ends(action: Callable[[], None]) -> None:
    """Runs action once our stdin is closed, which happens when the shell closes it, exits, crashes or is killed."""
    def run() -> None:
        try:
            _until_closed()
        except Exception:  # noqa: BLE001 - no usable stdin counts as "no shell"
            pass
        action()

    threading.Thread(target=run, daemon=True, name="shell-watch").start()


def hard_exit(code: int) -> None:
    """Ends this process at once, whatever its threads are doing. Where they were goes to stderr (the log file)."""
    try:
        faulthandler.dump_traceback(all_threads=True)
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    if os.name == "nt":
        os.kill(os.getpid(), code)       # TerminateProcess; os._exit would wait for the library loader
    os._exit(code)


def terminate(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    except OSError:
        pass
