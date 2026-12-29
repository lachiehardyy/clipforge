"""Sets up the two caption helpers by itself, once, in the background:

  timing   WhisperMLX's aligner (wordtimes.py): when exactly each word is said.   about 1.2 GB in data/captions/timing
  motion   Remotion (captionfx.py): captions that pop, bounce and light up.       about 0.7 GB in data/captions/motion

Each has its own private copies of what it needs, so nothing else on the Mac is touched and ClipForge's own Python stays
as it is. Until one is ready, or if it can't be set up here, clips are made with the times and captions as before.
"""
import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
import threading
import time
import traceback
from pathlib import Path

import localai

HERE = Path(__file__).resolve().parent
KINDS = ("timing", "motion")
VERSION = {"timing": "1", "motion": "1"}       # raise one to set that helper up again
NEED_GB = 6                                    # free disk space wanted before downloading anything
RETRY = 6 * 3600
NODE = "v22.24.0"
NODE_SHA = {"darwin-arm64": "3c50870c74752340f1413be9b5005f1b1d71dbbe8e1a890a9425568614a75b5b",
            "darwin-x64": "c31d8e8e0312aa534472f9bbc08745cc00df11ec32038a29a52c34a486478741",
            "linux-x64": "041b90ba23e6cdf953295aa9eb437e4eba1e161eb492d52b63c1860ae428a463"}
_state = {k: {"state": None, "error": None, "at": 0.0} for k in KINDS}
_lock = threading.Lock()


def home(kind):
    return localai.DATA / "captions" / kind


def _marker(kind):
    return home(kind) / "ready"


def wanted(kind):
    """Switched on in Settings (both are, unless switched off)."""
    key = {"timing": "caption_timing", "motion": "caption_motion"}[kind]
    try:
        import db
        first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)
        return (db.get_settings(first["id"]) if first else {}).get(key) != "off"
    except Exception:
        return True


def installed(kind):
    try:
        return _marker(kind).read_text().strip() == VERSION[kind]
    except (OSError, TypeError):
        return False


def ready(kind):
    return installed(kind) and wanted(kind)


def status():
    return {k: {"on": wanted(k), "ready": installed(k), "possible": unsupported(k) is None, "reason": unsupported(k),
                "state": _state[k]["state"], "error": _state[k]["error"]} for k in KINDS}


def unsupported(kind):
    if os.environ.get("CLIPFORGE_CAPTIONKIT_FORCE"):      # tests
        return None
    if platform.system() != "Darwin":
        return "Only on a Mac."
    if kind == "timing" and platform.machine() != "arm64":
        return "Needs an Apple Silicon Mac (M1 or newer)."
    return None


def timing_python():
    return home("timing") / "venv" / "bin" / "python"


def timing_env(offline=True):
    env = dict(os.environ, HF_HOME=str(home("timing") / "models"), HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
    env.pop("HF_HUB_OFFLINE", None)
    if offline:
        env["HF_HUB_OFFLINE"] = "1"
    return env


def node():
    return home("motion") / "node" / "bin" / "node"


def motion_env():
    return dict(os.environ, CAPTIONFX_HOME=str(home("motion")), PATH=f"{node().parent}{os.pathsep}{os.environ.get('PATH', '')}")


def _install_timing():
    import wordtimes
    uv = localai._get_uv()
    d = home("timing")
    alone, rest = wordtimes.packages()
    if not timing_python().exists():
        shutil.rmtree(d / "venv", ignore_errors=True)
        localai._run(uv + ["venv", "--python", "3.12", str(d / "venv")], timeout=1200)
    pip = uv + ["pip", "install", "--python", str(timing_python())]
    localai._run(pip + rest, timeout=3600)
    localai._run(pip + ["--no-deps"] + alone, timeout=900)
    localai._run([str(timing_python()), str(HERE / "wordtimes_worker.py"), "download"], timeout=3600, env=timing_env(False))
    localai._run([str(timing_python()), "-c", "from whispermlx import alignment"], timeout=600, env=timing_env())


def _install_motion():
    import requests
    d = home("motion")
    plat = f"{'darwin' if platform.system() == 'Darwin' else 'linux'}-{'arm64' if platform.machine() == 'arm64' else 'x64'}"
    if not node().exists():
        name = f"node-{NODE}-{plat}"
        tgz = d / f"{name}.tar.gz"
        with requests.get(f"https://nodejs.org/dist/{NODE}/{name}.tar.gz", stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(tgz, "wb") as f:
                for part in r.iter_content(1 << 20):
                    f.write(part)
        if hashlib.sha256(tgz.read_bytes()).hexdigest() != NODE_SHA[plat]:
            tgz.unlink()
            raise RuntimeError("The download of Node.js was damaged.")
        with tarfile.open(tgz) as t:
            t.extractall(d, filter="tar")
        shutil.rmtree(d / "node", ignore_errors=True)
        (d / name).rename(d / "node")
        tgz.unlink()
    for f in ("package.json", "package-lock.json"):
        shutil.copy(HERE / "captionfx" / f, d / f)
    npm = d / "node" / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js"
    localai._run([str(node()), str(npm), "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund", "--prefix", str(d)],
                 timeout=1800, env=motion_env())
    import captionfx
    if not captionfx.BROWSER:
        subprocess.run([str(node()), str(HERE / "captionfx" / "render.mjs"), "--browser"], cwd=d, env=motion_env(), check=True,
                       capture_output=True, text=True, timeout=1800)
    captionfx.self_test()


def install(kind):
    """Set one helper up now. Raises when it can't."""
    home(kind).mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(str(home(kind))).free < NEED_GB * 1e9:
        raise RuntimeError(f"Less than {NEED_GB} GB of free disk space.")
    {"timing": _install_timing, "motion": _install_motion}[kind]()
    _marker(kind).write_text(VERSION[kind])


def _due(kind):
    s = _state[kind]
    return wanted(kind) and not installed(kind) and unsupported(kind) is None and \
        not (s["state"] == "error" and time.time() - s["at"] < RETRY)


def ensure():
    """Set up whatever is missing, one after the other. Called at start and every hour; tries again later on trouble."""
    if not localai.DATA or not _lock.acquire(blocking=False):
        return
    try:
        for kind in KINDS:
            if not _due(kind):
                continue
            _state[kind].update(state="running", error=None, at=time.time())
            try:
                install(kind)
                _state[kind].update(state="done", at=time.time())
                print(f"[clipforge] Captions: {kind} is set up")
            except Exception as e:
                err = getattr(e, "stderr", None) or str(e)
                _state[kind].update(state="error", error=str(err)[-300:], at=time.time())
                print(f"[clipforge] Captions: {kind} couldn't be set up yet: {str(err)[-300:]}")
    finally:
        _lock.release()


def start():
    def loop():
        time.sleep(120)              # the app first
        while True:
            try:
                import storage
                if not storage.on_battery():
                    ensure()
            except Exception:
                traceback.print_exc()
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="captionkit").start()
