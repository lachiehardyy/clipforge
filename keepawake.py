"""Keep the Mac awake while it is plugged in, so creators are still checked and clipped overnight.

A sleeping Mac runs nothing, so ClipForge can't notice a stream (or clip its replay) until it wakes. This asks macOS
not to go to sleep by itself, using Apple's own `caffeinate -s`, which only applies while the Mac is on its charger:
on battery the Mac sleeps as normal, so the battery is never drained. The screen still turns off as usual.

Limits, said plainly in the app:
  - Closing the lid still puts a MacBook to sleep (unless it is connected to an external display).
  - If the Mac does sleep, ClipForge catches up when it wakes: every replay a tracked creator streamed in the
    meantime is found and clipped (see monitor.to_clip).

Switched on by default (Settings > Monitoring > "Stay awake on the charger"); it only does anything while at least one
creator is being followed automatically and ClipForge is open."""
import os
import subprocess
import sys
import threading

import db

_proc = None
_lock = threading.Lock()


def supported():
    return sys.platform == "darwin"


def enabled(st):
    return str(st.get("keep_awake", "1") if st.get("keep_awake") is not None else "1").strip() not in ("0", "false", "")


def wanted():
    """On if any person who follows creators automatically has the setting on (it is on unless switched off)."""
    for r in db.q("SELECT DISTINCT user_id FROM creators WHERE status='active' AND auto=1"):
        if enabled(db.get_settings(r["user_id"])):
            return True
    return False


def running():
    return _proc is not None and _proc.poll() is None


def on_charger():
    """True / False, or None when it can't be told (not a Mac)."""
    if not supported():
        return None
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
        return "AC Power" in out
    except Exception:
        return None


def sync():
    """Start or stop the keep-awake request to match the setting. Called every minute by the monitor."""
    global _proc
    if not supported():
        return False
    with _lock:
        want = wanted()
        if want and not running():
            try:
                # -s: stop system sleep, only while on AC power. -w: ends by itself if ClipForge quits.
                _proc = subprocess.Popen(["caffeinate", "-s", "-w", str(os.getpid())],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                _proc = None
        elif not want and running():
            _proc.terminate()
            _proc = None
        return running()


def status(user_id):
    st = db.get_settings(user_id)
    return {"supported": supported(), "enabled": enabled(st), "active": running(), "on_charger": on_charger()}
