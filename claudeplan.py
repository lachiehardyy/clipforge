"""Claude writes the hooks and post captions through your own Claude plan (Pro or Max), so there's no API bill.

ClipForge runs Claude Code, Anthropic's own command, on this Mac (`claude -p`, documented at
code.claude.com/docs/en/headless). You sign in to it yourself, on Anthropic's page: ClipForge never sees, stores or
passes on your Claude sign-in. What it writes counts towards your plan's normal usage limit, so ClipForge:
  * asks at most DAILY_MAX times a day,
  * stops once 90% of the plan's limit is used, until that limit resets,
  * never runs with an API key, and stops if paid usage credits are ever being used.
Whenever it isn't available, the built-in AI writes the hooks as before.
"""
import base64
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

PLAN = "claude-plan"        # stands in for an API key where the writer is chosen (see pipeline.claude_key_for)
MODEL = "sonnet"            # much stronger than what fits on the Mac, and lighter on the plan's limit than Opus
DAILY_MAX = 100             # about 30 clips a day: write, check, and a rewrite for some
KEEP_FOR_LIVE = 8           # of DAILY_MAX, only for a standout moment that is live right now (instant.py)
START, FULL_BY = 40, 18      # the share is spread over the day: this many at midnight, all of it from 6 PM (see share)
KEEP_FOR_HOOKS = 20         # the day's last requests only write hooks; checking them goes back to the built-in AI
TIMEOUT = 180
NEAR_LIMIT = 0.9            # the last 10% of the plan is left for you
STATUS_FOR = 300            # how long a sign-in check is trusted
INSTALLER = "https://claude.ai/install.sh"
SYSTEM = "You write on-screen hooks and captions for short video clips. Reply only with the JSON you are asked for."

_lock = threading.RLock()
_me = threading.local()
_one = threading.Lock()     # one request at a time: the Mac has little memory
_signed = {"at": 0.0, "ok": False, "expires": None}
_job = {"state": "", "message": "", "url": ""}      # installing / signing in, for the Settings page


class PlanError(RuntimeError):
    """Claude couldn't write this one. `wait`: seconds before trying again."""

    def __init__(self, message, wait=600):
        super().__init__(message)
        self.wait = wait


def _file():
    import localai
    return Path(localai.DATA) / "claude_plan.json"


def _load():
    try:
        d = json.loads(_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(**new):
    with _lock:
        d = {**_load(), **new}
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(f)


def _today():
    return time.strftime("%Y-%m-%d")


def used_today():
    d = _load()
    return int(d.get("n") or 0) if d.get("day") == _today() else 0


def pause(message, wait):
    _save(until=time.time() + max(60, wait), error=message)


def command():
    """Where Claude Code is installed, or None. (The app is started without your shell's PATH, so look in the usual
    places too.)"""
    for p in (Path.home() / ".local/bin/claude", Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude")):
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return shutil.which("claude")


def _env():
    """No API key or other Claude settings may leak in: only the sign-in you did yourself counts."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("ANTHROPIC", "CLAUDE"))}


def signed_in(fresh=False):
    """True if Claude Code is signed in with a Claude account (an API key sign-in would be billed, so it doesn't count)."""
    cmd = command()
    if not cmd:
        return False
    with _lock:
        if not fresh and time.time() - _signed["at"] < STATUS_FOR:
            return _signed["ok"]
        ok, expires = False, None
        try:
            r = subprocess.run([cmd, "auth", "status"], capture_output=True, text=True, timeout=30, env=_env(),
                               stdin=subprocess.DEVNULL)
            d = json.loads(r.stdout)
            ok = bool(d.get("loggedIn")) and d.get("authMethod") == "claude.ai"
            expires = d.get("loginExpiresAt")
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
            pass
        _signed.update(at=time.time(), ok=ok, expires=expires)
        return ok


def urgent(yes):
    """What this thread asks from now on is (not) for a clip that has to go up right away: it may use KEEP_FOR_LIVE too."""
    _me.urgent = bool(yes)


def share():
    """How many of the day's requests may be used by now: START at midnight, all of them by FULL_BY. A night of streams
    used up a whole day's share by 8 AM (23 December), and then the built-in AI wrote everything until midnight."""
    now = time.localtime()
    return int(START + (DAILY_MAX - START) * min(1.0, (now.tm_hour + now.tm_min / 60) / FULL_BY))


def usable(spare=0):
    """Claude can be asked right now. spare: how many of today's requests must be left over for something else."""
    most = DAILY_MAX if getattr(_me, "urgent", False) else min(share() - spare, DAILY_MAX - KEEP_FOR_LIVE)
    return time.time() >= float(_load().get("until") or 0) and used_today() < most and signed_in()


def status():
    d, ok = _load(), signed_in()
    waiting = time.time() < float(d.get("until") or 0)
    return {"installed": bool(command()), "signed_in": ok, "expires": _signed["expires"] if ok else None,
            "used_today": used_today(), "daily_max": DAILY_MAX, "error": d.get("error") or "" if waiting else "",
            "until": d.get("until") if waiting else None, "last_ok": d.get("last_ok") or 0, "job": dict(_job)}


class NoPictures(PlanError):
    """Claude Code didn't take the pictures. Ask again in words."""


# ---------------------------------------------------------------- one request

_blind = {"until": 0.0}     # pictures didn't work: words only until then


def sees():
    """Can pictures be sent along?"""
    return time.time() >= _blind["until"]


def _message(prompt, images):
    """A prompt with pictures, as Claude Code reads it on --input-format stream-json
    (code.claude.com/docs/en/agent-sdk/streaming-vs-single-mode)."""
    return json.dumps({"type": "user", "parent_tool_use_id": None, "message": {"role": "user", "content": [
        *({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(j).decode()}}
          for j in images), {"type": "text", "text": prompt}]}}, ensure_ascii=False) + "\n"


def _args(cmd, schema, system=SYSTEM, images=False):
    return [cmd, "-p", *(["--input-format", "stream-json"] if images else []), "--model", MODEL, "--effort", "medium", "--output-format", "stream-json", "--verbose",
            "--json-schema", json.dumps(schema), "--system-prompt", system,
            # only writing: no tools, plugins, settings, hooks or saved chats
            "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
            "--no-session-persistence"]


def _run(args, prompt, timeout):
    """Run Claude Code in an empty folder. -> what it printed. Killed with everything it started if it takes too long."""
    with tempfile.TemporaryDirectory(prefix="clipforge-claude-") as td:
        p = subprocess.Popen(args, cwd=td, env=_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", start_new_session=True)
        try:
            out, err = p.communicate(prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(p)
            raise PlanError("Claude took too long to answer.")
        return out, err


def _kill(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        p.kill()
    p.communicate()


def _used(info):
    """How much of the plan's limit is used, 0 to 1. Taken as full when Claude warns without saying."""
    for k in ("utilization", "surpassedThreshold"):
        if isinstance(info.get(k), (int, float)):
            return info[k]
    return 1.0


def _limits(info):
    """Stop before your plan runs out (you need it too), and never run on paid usage credits."""
    if not info:
        return
    try:
        wait = float(info.get("resetsAt") or 0) - time.time()
    except (TypeError, ValueError):
        wait = 0
    wait = min(wait, 7 * 86400) if wait > 0 else 3600
    if info.get("isUsingOverage"):
        pause("Your plan's limit is used up and Claude has moved on to paid usage credits, so ClipForge stopped using it "
              "until the limit resets.", wait)
    elif info.get("status") == "rejected":
        pause("Your Claude plan has reached its limit. Claude writes hooks again when it resets.", wait)
    elif info.get("status") == "allowed_warning" and _used(info) >= NEAR_LIMIT:
        pause("Your Claude plan is close to its limit, so ClipForge is leaving the rest for you until it resets.", wait)


def _parse(out):
    """The reply and the plan's limit, from the lines Claude Code prints."""
    result, info = None, None
    for line in (out or "").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("type") == "rate_limit_event":
            info = d.get("rate_limit_info") or info
        elif d.get("type") == "result":
            result = d
    return result, info


def _answer(r):
    d = r.get("structured_output")
    if isinstance(d, dict):
        return d
    text = str(r.get("result") or "")
    try:
        d = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise PlanError("Claude's answer couldn't be read.", 60)
    return d


def ask(prompt, schema, timeout=TIMEOUT, system=SYSTEM, images=None):
    """One request on your Claude plan -> the parsed JSON reply. Raises PlanError when it can't be done.
    images: JPEGs for Claude to look at. NoPictures is raised when the request failed and they may be why."""
    cmd = command()
    if not cmd:
        raise PlanError("Claude Code isn't installed on this Mac.", 3600)
    with _one:
        if not usable():            # paused or used up while this one was waiting its turn
            raise PlanError(_load().get("error") or "Claude has used its share for now. It gets more through the day.", 60)
        with _lock:
            _save(day=_today(), n=used_today() + 1)
        try:
            out, err = _run(_args(cmd, schema, system, bool(images)), _message(prompt, images) if images else prompt, timeout)
        except OSError as ex:
            raise PlanError(f"Claude Code couldn't start ({ex.__class__.__name__}).")
    r, info = _parse(out)
    _limits(info)
    if not r or r.get("is_error"):
        why = str((r or {}).get("result") or err or "").strip()
        if (r or {}).get("api_error") == "no_credential" or "log in" in why.lower() or "/login" in why.lower():
            _signed.update(at=0.0, ok=False)
            raise PlanError("You're signed out of Claude. Sign in again in Settings → Local AI.")
        if images and usable():
            _blind["until"] = time.time() + 6 * 3600
            raise NoPictures(f"Claude couldn't look at the pictures ({why[:140] or 'no answer'}).")
        raise PlanError(f"Claude couldn't write this one ({why[:140] or 'no answer'}).")
    d = _answer(r)
    _save(last_ok=time.time())
    return d


def failed(ex):
    """Leave Claude alone for a while after an error, unless a longer pause (the plan's limit) is already set."""
    wait = getattr(ex, "wait", 600)
    with _lock:
        if float(_load().get("until") or 0) < time.time() + wait:
            pause(str(ex)[:300], wait)


def test():
    """For the Settings page's Test button. -> (ok, message, seconds)"""
    t = time.time()
    if not signed_in(fresh=True):
        return False, "Sign in to Claude first.", 0
    d = _load()
    if used_today() >= DAILY_MAX:
        return False, "Claude has written its share for today. It starts again tomorrow.", 0
    if used_today() >= min(share(), DAILY_MAX - KEEP_FOR_LIVE):
        return False, "You're signed in. Claude has used its share for now and gets more through the day.", 0
    if d.get("until") and time.time() < float(d["until"]):
        _save(until=0, error="")
    try:
        d = ask('Reply with this JSON: {"word": "ready"}',
                {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"],
                 "additionalProperties": False}, timeout=90)
        return True, str(d.get("word") or "ready")[:40], round(time.time() - t, 1)
    except PlanError as ex:
        failed(ex)
        return False, str(ex), round(time.time() - t, 1)


# ---------------------------------------------------------------- setting it up from the Settings page

def _install():
    """Anthropic's own installer, for this user only. -> an error in plain English, or ''."""
    import requests
    r = requests.get(INSTALLER, timeout=30)
    r.raise_for_status()
    if not r.text.startswith("#!"):
        return "Anthropic's installer couldn't be downloaded. Try again in a minute."
    p = subprocess.run(["/bin/bash", "-s"], input=r.text, capture_output=True, text=True, timeout=900, env=_env())
    if not command():
        return "Installing Claude Code failed: " + ((p.stderr or p.stdout).strip()[-200:] or "no reason given")
    return ""


def _sign_in(timeout=600):
    """Opens Anthropic's sign-in page in your browser and waits for you to approve it there. -> an error, or ''."""
    p = subprocess.Popen([command(), "auth", "login", "--claudeai"], env=_env(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)

    def read():
        for line in p.stdout:
            line = line.strip()
            if line.startswith("https://claude.ai/") or line.startswith("https://claude.com/"):
                _job["url"] = line
    threading.Thread(target=read, daemon=True).start()
    end = time.time() + timeout
    while p.poll() is None and time.time() < end:
        time.sleep(1)
    if p.poll() is None:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (OSError, AttributeError):
            p.kill()
        p.wait()
        return "The sign-in wasn't finished in 10 minutes. Press the button to try again."
    return "" if signed_in(fresh=True) else "The sign-in didn't go through. Press the button to try again."


def _setup():
    try:
        err = ""
        if not command():
            _job.update(message="Installing Claude Code…")
            err = _install()
        if not err and not signed_in(fresh=True):
            _job.update(message="Approve the sign-in on the Claude page that just opened in your browser.")
            err = _sign_in()
        if err:
            _job.update(state="error", message=err, url="")
            return
        _save(until=0, error="")
        _job.update(state="done", message="Signed in. Claude now writes the hooks and captions.", url="")
    except Exception as ex:
        _job.update(state="error", message=f"Setting it up failed ({ex.__class__.__name__}). Try again.", url="")


def start_setup():
    with _lock:
        if _job["state"] != "running":
            _job.update(state="running", message="Starting…", url="")
            threading.Thread(target=_setup, daemon=True, name="claude-setup").start()
    return dict(_job)
