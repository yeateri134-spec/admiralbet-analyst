"""The Windows Task Scheduler entry that starts a background run while the app is closed.

* Per user, with the user's own rights (LeastPrivilege) and only while that user is signed in: no administrator rights, no
  stored password. The credential store of the user is available, exactly as in the open app.
* Starts the installed desktop program with --background-cycle. That program has no console window; it starts the engine
  hidden, shows its notifications and ends.
* A run that was missed (computer off or asleep) starts when it becomes possible again; it never wakes the computer.
* Turned on only by the user (setting automation.background), removed when turned off and by the uninstaller."""
from __future__ import annotations

import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from ..config import CONFIG

NAME = "AdmiralBet Analyst Background"
LIMITS = ("It runs only while the computer is on, awake, and you are signed in to Windows. It does not wake the computer. "
          "Runs missed while it was off are made up at the next start: each task looks at what is due then. Prices that "
          "were not read before kick-off cannot be read later.")
_state: dict = {"installed": None, "error": None, "checked_at": None}


def exe_path() -> Path | None:
    """The desktop program, as told by the desktop shell. Without it there is nothing to schedule."""
    p = os.environ.get("ABA_DESKTOP_EXE", "").strip()
    return Path(p) if p and Path(p).is_file() and p.lower().endswith(".exe") else None


def supported() -> tuple[bool, str]:
    if os.name != "nt":
        return False, "only in the Windows desktop app"
    if exe_path() is None:
        return False, "only in the installed Windows desktop app"
    return True, ""


def task_name() -> str:
    """One entry per Windows user: names are shared by all users of a computer."""
    return f"{NAME} ({os.environ.get('USERNAME', 'user')})"


def task_xml(exe: str, data_dir: str, minutes: int, user: str, start: datetime) -> str:
    if '"' in exe or '"' in data_dir:
        raise ValueError("a quote in a path")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Collects matches and prices, settles results and prepares the analysis while AdmiralBet Analyst is closed. It never places a bet.</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition><Interval>PT{int(minutes)}M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <StartBoundary>{start.strftime('%Y-%m-%dT%H:%M:%S')}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{escape(exe)}</Command><Arguments>--background-cycle --data-dir "{escape(data_dir)}"</Arguments></Exec>
  </Actions>
</Task>
"""


def _schtasks(*args: str) -> tuple[int, str]:
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "schtasks.exe"
    r = subprocess.run([str(exe), *args], capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode, (r.stdout + r.stderr).decode("mbcs" if os.name == "nt" else "utf-8", "replace").strip()


def _current_xml() -> str | None:
    code, out = _schtasks("/Query", "/TN", task_name(), "/XML")
    return out if code == 0 else None


def sync(enabled: bool, minutes: int) -> dict:
    """Makes the entry match the setting. Never raises: the reason of a failure is shown on the Automation page."""
    ok, _ = supported()
    if not ok:
        return dict(_state)
    err = None
    try:
        exe, have = str(exe_path()), _current_xml()
        if enabled:
            same = have is not None and escape(exe) in have and f"<Interval>PT{int(minutes)}M</Interval>" in have
            if not same:
                user = "\\".join(x for x in (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")) if x)
                xml = task_xml(exe, str(CONFIG.data_dir), minutes, user, datetime.now().replace(microsecond=0))
                fd, tmp = tempfile.mkstemp(suffix=".xml")
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(xml.encode("utf-16"))
                    code, out = _schtasks("/Create", "/TN", task_name(), "/XML", tmp, "/F")
                finally:
                    os.unlink(tmp)
                err = None if code == 0 else f"Windows refused the entry: {out[:300]}"
        elif have is not None:
            code, out = _schtasks("/Delete", "/TN", task_name(), "/F")
            err = None if code == 0 else f"Windows did not remove the entry: {out[:300]}"
        installed = _current_xml() is not None
        if enabled and not installed and err is None:
            err = "the entry was not found after it was created"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        installed, err = None, f"{type(e).__name__}: {e}"
    _state.update(installed=installed, error=err, checked_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    return dict(_state)


def status(settings: dict) -> dict:
    from ..pipeline.cycle import history
    ok, why = supported()
    runs = history()
    return {"supported": ok, "reason": why, "enabled": bool(settings["automation.background"]),
            "minutes": int(settings["automation.background_minutes"]), **_state, "task_name": task_name() if ok else None,
            "limits": LIMITS, "last_run": runs[0] if runs else None, "runs": runs[:10]}
