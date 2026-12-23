"""In-app updates from a GitHub repository (public, or private with a read-only token)."""
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import requests

API = os.environ.get("CLIPFORGE_GITHUB_API", "https://api.github.com")
HERE = Path(__file__).parent
BRANCH = "main"
_cache = {"t": 0.0, "repo": None, "data": None}


def current_version():
    try:
        return int(re.sub(r"\D", "", (HERE / "VERSION").read_text())[:12] or 0)
    except Exception:
        return 0


def pretty(v):
    s = str(v)
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]} #{s[8:] or '0'}" if len(s) >= 8 else s


def default_repo():
    try:
        return json.loads((HERE / "update.json").read_text()).get("repo", "") or ""
    except Exception:
        return ""


def config(settings):
    repo = (settings.get("update_repo") or default_repo()).strip().strip("/")
    repo = re.sub(r"^https?://github\.com/", "", repo)
    return repo, (settings.get("update_token") or "").strip()


def _headers(token, raw=False):
    h = {"User-Agent": "ClipForge", "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _first_block(text):
    block = []
    for line in text.strip().splitlines():
        if not line.strip() and block:
            break
        if line.strip():
            block.append(line.rstrip())
    return "\n".join(block[:8])


def check(settings, force=False):
    cur = current_version()
    repo, token = config(settings)
    base = {"current": cur, "current_pretty": pretty(cur), "repo": repo,
            "can_apply": shutil.which("bash") is not None and (HERE / "check_update.sh").exists()}
    if not repo:
        return {**base, "configured": False, "available": False}
    if not force and _cache["repo"] == repo and time.time() - _cache["t"] < 600 and _cache["data"]:
        return {**base, **_cache["data"]}
    try:
        r = requests.get(f"{API}/repos/{repo}/contents/VERSION", params={"ref": BRANCH}, headers=_headers(token, True), timeout=8)
        if r.status_code == 404:
            data = {"configured": True, "available": False,
                    "error": "Couldn't find that repository. Check the name, and add an access token if it is private."}
        elif not r.ok:
            data = {"configured": True, "available": False, "error": f"GitHub said {r.status_code}. Try again in a minute."}
        else:
            latest = int(re.sub(r"\D", "", r.text)[:12] or 0)
            notes = ""
            try:
                n = requests.get(f"{API}/repos/{repo}/contents/CHANGES.txt", params={"ref": BRANCH}, headers=_headers(token, True), timeout=8)
                if n.ok:
                    notes = _first_block(n.text)
            except Exception:
                pass
            data = {"configured": True, "available": latest > cur, "latest": latest, "latest_pretty": pretty(latest), "notes": notes}
    except Exception:
        data = {"configured": True, "available": False, "error": "Couldn't reach GitHub. Check your internet connection."}
    if "error" not in data:
        _cache.update(t=time.time(), repo=repo, data=data)
    return {**base, **data}


def download(settings, info):
    """Put the latest code (what check() found) in Update/ as a zip. -> its path"""
    repo, token = config(settings)
    upd = HERE / "Update"
    upd.mkdir(exist_ok=True)
    dest = upd / f"ClipForge-github-{info['latest']}.zip"
    part = dest.with_suffix(".part")              # a half download must never look like an update
    try:
        with requests.get(f"{API}/repos/{repo}/zipball/{BRANCH}", headers=_headers(token), stream=True, timeout=60) as r:
            if not r.ok:
                raise RuntimeError(f"Download failed ({r.status_code}).")
            with open(part, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
        try:
            with zipfile.ZipFile(part) as z:
                names = z.namelist()
                ok = z.testzip() is None and any(n.endswith("/app.py") for n in names) \
                    and any(n.endswith("/VERSION") for n in names)
        except zipfile.BadZipFile:
            ok = False
        if not ok:
            raise RuntimeError("The download didn't look like a ClipForge update.")
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


def launch(port, auto=False):
    """Restart into the downloaded version through a helper that outlives this process. auto: nobody is there to answer
    a question, so a zip in the Downloads folder is left alone."""
    subprocess.Popen(["bash", str(HERE / "run_update.sh"), str(port)], cwd=HERE, start_new_session=True,
                     env={**os.environ, "CLIPFORGE_AUTO": "1" if auto else ""},
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def apply(settings, port):
    """"Update now": download the latest code and restart into it."""
    info = check(settings, force=True)
    if info.get("error"):
        raise RuntimeError(info["error"])
    if not info.get("available"):
        raise RuntimeError("You already have the latest version.")
    if not info["can_apply"]:
        raise RuntimeError("Automatic updates need macOS or Linux.")
    download(settings, info)
    launch(port)
    return {"ok": True, "to": info["latest_pretty"]}
