"""Local AI for titles, captions, second opinions and describing what is on screen.

Two ways to run it, both optional (ClipForge always works with its built-in rules):
  1. Built in: Settings → Local AI → "Download AI model". ClipForge sets up its own small AI engine (Apple's MLX) in
     data/ai and downloads a small text model and a small vision model. They run inside ClipForge, no other app needed.
     Apple Silicon Macs on macOS 14 or newer only.
  2. Ollama (the older way): if the Ollama app is running and a model is picked in Settings, that is used instead
     when the built-in models aren't downloaded.

The built-in models run in a separate helper process with its own Python (data/ai/venv), so their large libraries
never clash with ClipForge's own, a crash there can't take ClipForge down, and the memory is given back to the Mac
a few minutes after the last request.
"""
import base64
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CLIPFORGE_DATA", HERE / "data")).resolve()
OLLAMA = "http://localhost:11434"
BUILTIN = "builtin"           # used in place of an Ollama address when the built-in models should answer

# Small 4-bit models that run comfortably on an 8 GB M1. size_gb is the download.
MODELS = {
    "text": {"repo": "mlx-community/Llama-3.2-3B-Instruct-4bit", "label": "Llama 3.2 3B", "size_gb": 1.8, "ram_gb": 2.5,
             "does": "titles, captions and second opinions on clips"},
    "vision": {"repo": "mlx-community/Qwen2-VL-2B-Instruct-4bit", "label": "Qwen2-VL 2B", "size_gb": 1.3, "ram_gb": 2,
               "does": "describes what is on screen in a moment"},
}
# The writer: a bigger model just for the on-screen hook and the post caption, where quality matters most.
# The strongest one this Mac's memory can hold comfortably next to ClipForge and a browser (needs ~2x its size free).
WRITERS = [  # (needs at least this much RAM in GB, repo, label, download GB)
    (23, "mlx-community/Qwen3-14B-4bit", "Qwen3 14B", 8.3),
    (15, "mlx-community/Qwen3-8B-4bit", "Qwen3 8B", 4.6),
    (0, "mlx-community/Qwen3-4B-Instruct-2507-4bit", "Qwen3 4B", 2.3),
]
WRITER_TIMEOUT = 150          # seconds for one hook+caption; slower than this and the small model takes over for a while
_writer_slow_until = [0.0]


def writer_choice(ram_gb=None):
    ram = _ram_gb() if ram_gb is None else ram_gb
    for need, repo, label, gb in WRITERS:
        if ram >= need:
            return {"repo": repo, "label": label, "size_gb": gb, "ram_gb": round(gb * 1.4, 1),
                    "does": "the on-screen hook and the post caption"}
    return None


ENGINE_PACKAGES = ["mlx-lm>=0.32.2,<0.33", "mlx-vlm>=0.8.4,<0.9", "huggingface_hub"]
ENGINE_GB = 0.7
IDLE_SECONDS = 180            # give the memory back after this long without a request

_job = {"state": None, "step": "", "message": "", "progress": 0.0}
_job_lock = threading.Lock()


def configure(data_dir):
    global DATA
    if data_dir:
        DATA = Path(data_dir).resolve()


def ai_dir():
    return DATA / "ai"


def venv_python():
    return ai_dir() / "venv" / "bin" / "python"


def models_dir():
    return ai_dir() / "models"


def _marker(name):
    return ai_dir() / f"{name}.ok"


# ---------------------------------------------------------------- what this Mac can do

def _macos_major():
    try:
        return int((platform.mac_ver()[0] or "0").split(".")[0])
    except ValueError:
        return 0


def unsupported_reason():
    """None if the built-in models can run here, else a plain-English reason."""
    if os.environ.get("CLIPFORGE_LOCALAI_FORCE"):      # tests
        return None
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return "The built-in AI needs an Apple Silicon Mac (M1 or newer). You can still use Ollama instead."
    if _macos_major() < 14:
        return "The built-in AI needs macOS 14 (Sonoma) or newer. Update macOS, or use Ollama instead."
    return None


def engine_ready():
    return _marker("engine").exists() and venv_python().exists()


def model_ready(kind):
    if not (engine_ready() and _marker(kind).exists()):
        return False
    if kind == "writer":         # downloaded, and still the model this Mac should use
        try:
            return _marker(kind).read_text().strip() == MODELS["writer"]["repo"]
        except OSError:
            return False
    return True


def writer_usable():
    return model_ready("writer") and time.time() >= _writer_slow_until[0]


def writer_was_slow(minutes=30):
    """The writer timed out or failed: let the small model write hooks for a while."""
    _writer_slow_until[0] = time.time() + minutes * 60


def ensure_writer(wait=False, timeout=3600):
    """Download the writer model in the background if the built-in AI is set up but the writer isn't there yet
    (no button: it just appears). With wait=True, block until it's ready, failed or `timeout` passes. -> ready?"""
    if model_ready("writer"):
        return True
    if unsupported_reason() or not model_ready("text"):
        return False
    with _job_lock:
        busy = _job.get("state") == "running"
        if not busy:
            _job.update(state="running", step="writer", message="Downloading a stronger AI for hooks and captions…",
                        progress=0.0, detail=None)
    if not busy:
        def run():
            try:
                download_model("writer", 0.0, 0.99)
                _set(state="done", step="done", progress=1.0,
                     message="Ready. Hooks and captions are now written by " + MODELS["writer"]["label"] + ".")
            except Exception as e:
                _set(state="error", message="The stronger AI for hooks didn't download: " + str(e)[-200:] +
                     " ClipForge keeps using the smaller one.", detail=str(e)[-300:])
        threading.Thread(target=run, daemon=True, name="localai-writer").start()
    t0 = time.time()
    while wait and time.time() - t0 < timeout:
        if model_ready("writer"):
            return True
        if _job.get("state") in ("error", "done") and not model_ready("writer"):
            return False
        time.sleep(5)
    return model_ready("writer")


def _dir_bytes(p):
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def status():
    out = {"possible": unsupported_reason() is None, "reason": unsupported_reason(), "engine": engine_ready(),
           "models": {}, "job": dict(_job), "running": _worker.alive()}
    for kind, m in MODELS.items():
        out["models"][kind] = {**m, "ready": model_ready(kind)}
    out["disk_gb"] = round(_dir_bytes(ai_dir()) / 1e9, 1) if ai_dir().exists() else 0
    out["download_gb"] = round(ENGINE_GB + sum(m["size_gb"] for m in MODELS.values()), 1)
    return out


# ---------------------------------------------------------------- download and set up

def _uv():
    """Find uv (the Python helper ClipForge's installer may already have downloaded)."""
    for c in (shutil.which("uv"), str(Path.home() / ".local/bin/uv"), str(Path.home() / ".cargo/bin/uv"),
              "/opt/homebrew/bin/uv", "/usr/local/bin/uv"):
        if c and os.path.exists(c) and os.access(c, os.X_OK):
            return [c]
    try:
        import importlib.util
        if importlib.util.find_spec("uv"):
            return [sys.executable, "-m", "uv"]
    except Exception:
        pass
    return None


def _run(cmd, timeout=3600, env=None):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "").strip()[-400:] or f"exit {r.returncode}")
    return r.stdout


def _get_uv():
    uv = _uv()
    if uv:
        return uv
    # ClipForge's own Python may have no pip if it was made by uv; ensurepip puts it back.
    try:
        _run([sys.executable, "-m", "pip", "--version"], timeout=60)
    except Exception:
        _run([sys.executable, "-m", "ensurepip", "--upgrade"], timeout=600)
    _run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", "uv"], timeout=900)
    uv = _uv()
    if not uv:
        raise RuntimeError("Could not set up the Python helper (uv).")
    return uv


def _worker_env(offline):
    env = dict(os.environ)
    env.update(HF_HOME=str(models_dir()), HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false",
               TRANSFORMERS_NO_ADVISORY_WARNINGS="1", PYTHONUNBUFFERED="1")
    if offline:
        env["HF_HUB_OFFLINE"] = "1"
    return env


def _set(**kw):
    with _job_lock:
        _job.update(**kw)


def install_engine():
    if engine_ready():
        return
    ai_dir().mkdir(parents=True, exist_ok=True)
    _set(step="engine", message="Setting up the AI engine (about 0.7 GB, one time)…", progress=0.02)
    uv = _get_uv()
    venv = ai_dir() / "venv"
    if not venv_python().exists():
        if venv.exists():
            shutil.rmtree(venv, ignore_errors=True)
        # mlx needs Python 3.11+; uv uses one already on this Mac or downloads a private copy just for this.
        _run(uv + ["venv", "--python", "3.12", str(venv)], timeout=1200)
    _set(progress=0.08)
    _run(uv + ["pip", "install", "--python", str(venv_python())] + ENGINE_PACKAGES, timeout=3600)
    _run([str(venv_python()), "-c", "import mlx.core, mlx_lm, mlx_vlm, huggingface_hub"], timeout=300)
    _marker("engine").write_text(time.strftime("%Y-%m-%d %H:%M"))


def download_model(kind, p0, p1):
    if model_ready(kind):
        return
    m = MODELS[kind]
    _set(step=kind, message=f"Downloading the {kind} model, {m['label']} ({m['size_gb']} GB)…", progress=p0)
    models_dir().mkdir(parents=True, exist_ok=True)
    want = m["size_gb"] * 1e9
    log = ai_dir() / "download.log"
    with open(log, "w") as lf:
        proc = subprocess.Popen([str(venv_python()), str(HERE / "localai_worker.py"), "download", m["repo"]],
                                env=_worker_env(False), stdout=lf, stderr=subprocess.STDOUT)
    base = _dir_bytes(models_dir())
    while proc.poll() is None:
        time.sleep(2)
        got = max(0, _dir_bytes(models_dir()) - base)
        _set(progress=round(p0 + (p1 - p0) * min(got / want, 0.99), 3),
             message=f"Downloading the {kind} model, {m['label']}: {got / 1e9:.1f} of about {m['size_gb']} GB…")
    if proc.returncode != 0:
        lines = log.read_text(errors="replace").strip().splitlines()
        err = [ln for ln in lines if ln.startswith("CLIPFORGE_ERROR: ")]
        raise RuntimeError(err[-1][17:] if err else " ".join(lines[-2:])[-300:] or "download failed")
    _marker(kind).write_text(m["repo"])


def start_install():
    """Download everything in the background. Safe to call twice."""
    why = unsupported_reason()
    if why:
        raise RuntimeError(why)
    with _job_lock:
        if _job.get("state") == "running":
            return dict(_job)
        _job.update(state="running", step="start", message="Starting…", progress=0.0, detail=None)

    def run():
        try:
            install_engine()
            download_model("text", 0.15, 0.6)
            download_model("vision", 0.6, 0.8)
            download_model("writer", 0.8, 0.97)
            _set(state="done", step="done", progress=1.0,
                 message="Ready. Titles, captions, second opinions and on-screen descriptions now use the built-in AI.")
        except Exception as e:   # say what went wrong in plain words, keep ClipForge running
            msg = str(e)
            if "No space left" in msg:
                msg = "The Mac ran out of disk space. Free up a few GB and press the button again."
            elif any(w in msg for w in ("Connect", "resolve", "timed out", "Timeout", "Network", "SSL", "Proxy", "403", "HTTPError")):
                msg = "The download was interrupted. Check the internet connection and press the button again (it carries on where it stopped)."
            else:
                msg = "The download didn't finish: " + msg[-300:]
            _set(state="error", message=msg, detail=str(e)[-300:])
    threading.Thread(target=run, daemon=True, name="localai-install").start()
    return dict(_job)


def remove():
    """Delete the built-in AI (engine and models) to free disk space."""
    if _job.get("state") == "running":
        raise RuntimeError("Wait for the download to finish first.")
    _worker.stop()
    if ai_dir().exists():
        shutil.rmtree(ai_dir(), ignore_errors=True)
    _set(state=None, step="", message="", progress=0.0)


# ---------------------------------------------------------------- the helper process

class _Worker:
    """One helper process that keeps the models loaded between requests; one request at a time."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()
        self.last = 0.0
        self._timer = None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _start(self):
        low_memory = _ram_gb() <= 9
        self.proc = subprocess.Popen(
            [str(venv_python()), str(HERE / "localai_worker.py"), "serve", "--one-model" if low_memory else "--keep-both"],
            env=_worker_env(True), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(ai_dir() / "worker.log", "a"),
            text=True, bufsize=1)
        line = self.proc.stdout.readline()          # {"ready": true} once the libraries are imported
        if not line or not json.loads(line).get("ready"):
            self.stop()
            raise RuntimeError("The built-in AI could not start.")

    def stop(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(timeout=5)
            except Exception:
                p.kill()

    def _idle_check(self):
        if self.alive() and time.time() - self.last >= IDLE_SECONDS and self.lock.acquire(blocking=False):
            try:
                if time.time() - self.last >= IDLE_SECONDS:
                    self.stop()
            finally:
                self.lock.release()
        if self.alive():
            self._arm()

    def _arm(self):
        t = threading.Timer(IDLE_SECONDS / 2, self._idle_check)
        t.daemon = True
        t.start()

    def ask(self, req, timeout):
        if not self.lock.acquire(timeout=timeout):
            raise TimeoutError("The built-in AI is busy.")
        try:
            if not self.alive():
                self._start()
                self._arm()
            self.proc.stdin.write(json.dumps(req) + "\n")
            self.proc.stdin.flush()
            box = {}
            reader = threading.Thread(target=lambda: box.update(line=self.proc.stdout.readline()), daemon=True)
            reader.start()
            reader.join(timeout)
            if reader.is_alive() or not box.get("line"):
                self.stop()      # stuck or crashed: start fresh next time
                raise TimeoutError("The built-in AI took too long.") if reader.is_alive() else RuntimeError("The built-in AI stopped.")
            r = json.loads(box["line"])
            if r.get("error"):
                raise RuntimeError(r["error"])
            return r.get("text", "")
        finally:
            self.last = time.time()
            self.lock.release()


_worker = _Worker()


def _ram_gb():
    try:
        if platform.system() == "Darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=3).stdout) / 1e9
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except Exception:
        return 8.0


# ---------------------------------------------------------------- what the rest of ClipForge calls

def ollama_available(host=OLLAMA):
    try:
        with urllib.request.urlopen(host + "/api/tags", timeout=2):
            return True
    except Exception:
        return False


def pick(st, kind="text"):
    """(host, model) to use for `kind` ("text" or "vision"), or (None, None) to use the built-in rules.
    The built-in models win when they're downloaded; Ollama is the fallback."""
    if kind == "writer":         # hooks and captions: the bigger model when it's there, else the normal text model
        if (st or {}).get("builtin_ai") != "off" and writer_usable():
            return BUILTIN, "writer"
        kind = "text"
    if (st or {}).get("builtin_ai") != "off" and model_ready(kind):
        return BUILTIN, kind
    model = (st or {}).get("ollama_model" if kind == "text" else "vision_model")
    if model and ollama_available():
        return OLLAMA, model
    return None, None


def parse_json(text):
    """The first JSON object in a model's reply (small models sometimes add words or ``` around it)."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = (ch == "\\") and not esc
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("The model didn't reply with JSON.")


def ask(host, model, prompt, images=None, json_reply=True, temperature=0.2, max_tokens=400, timeout=180):
    """Ask a local model. `images` are JPEG bytes. Returns the parsed JSON (json_reply) or the reply text."""
    if host == BUILTIN:
        kind = "vision" if images or model == "vision" else "text"
        repo = MODELS["writer"]["repo"] if model == "writer" and kind == "text" else MODELS[kind]["repo"]
        if json_reply:
            prompt += "\nReply with the JSON object only, no other words."
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for k, b in enumerate(images or []):
                p = Path(td) / f"{k}.jpg"
                p.write_bytes(b)
                paths.append(str(p))
            text = _worker.ask({"kind": kind, "repo": repo, "prompt": prompt, "images": paths, "no_think": True,
                                "max_tokens": max_tokens, "temperature": temperature}, timeout)
        text = re.sub(r"(?s)<think>.*?</think>", "", text or "").strip()
        return parse_json(text) if json_reply else text.strip()
    body = {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": temperature, "num_predict": max_tokens}}
    if json_reply:
        body["format"] = "json"
    if images:
        body["images"] = [base64.b64encode(j).decode() for j in images]
    req = urllib.request.Request(host + "/api/generate", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        text = json.load(r).get("response", "")
    return parse_json(text) if json_reply else text.strip()


MODELS["writer"] = writer_choice()        # picked once, from this Mac's memory
