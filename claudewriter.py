"""Claude writes the on-screen hooks and post captions when an Anthropic API key is saved in Settings.

It is the strongest writer ClipForge can use: much better than the models that fit on a MacBook Air at telling who said
what to whom and at teasing a payoff instead of repeating a line. It is optional and runs in the cloud, so it needs the
internet and costs a few cents per clip on the Anthropic account. Without a key (or when it fails) the local AI writes
them as before."""
import json
import threading
import time

MODEL = "claude-opus-5-5"
TIMEOUT = 120              # seconds for one request (the SDK retries twice on its own)

_state = {"until": 0.0, "error": "", "last_ok": 0.0}
_lock = threading.Lock()


def _schema():
    import captions
    return {
        "type": "object",
        "properties": {
            "on_screen": {"type": "string"},
            "what_happens": {"type": "string"},
            "options": {"type": "array", "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "kind": {"type": "string", "enum": captions.KINDS}},
                "required": ["text", "kind"], "additionalProperties": False}},
            "top3": {"type": "array", "items": {"type": "integer"}},
            "best": {"type": "integer"},
            "post_title": {"type": "string"},
            "niche": {"type": "string", "enum": captions.NICHE_WORDS},
        },
        "required": ["on_screen", "what_happens", "options", "top3", "best", "post_title", "niche"],
        "additionalProperties": False,
    }


def installed():
    try:
        import anthropic  # noqa: F401
        return True
    except ImportError:
        return False


def usable():
    """False while waiting out an error (a bad key waits an hour, other errors 10 minutes)."""
    return installed() and time.time() >= _state["until"]


def failed(ex):
    import anthropic
    wait = 3600 if isinstance(ex, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)) else 600
    with _lock:
        _state["until"] = time.time() + wait
        _state["error"] = describe(ex)


def describe(ex):
    """A plain-English reason for the Settings page."""
    try:
        import anthropic
    except ImportError:
        return "The Claude component isn't installed yet. It installs with the next update."
    if isinstance(ex, anthropic.AuthenticationError):
        return "Anthropic says this API key isn't valid. Copy it again from console.anthropic.com."
    if isinstance(ex, anthropic.PermissionDeniedError):
        return "This API key isn't allowed to use Claude. Check the key's workspace at console.anthropic.com."
    if isinstance(ex, anthropic.RateLimitError):
        return "Anthropic is limiting requests right now (or the account is out of credit). Trying again in 10 minutes."
    if isinstance(ex, anthropic.APIConnectionError):
        return "Couldn't reach Anthropic. Check the internet connection."
    if isinstance(ex, anthropic.BadRequestError) and "credit" in str(ex).lower():
        return "The Anthropic account is out of credit. Add some at console.anthropic.com → Billing."
    if isinstance(ex, anthropic.APIStatusError):
        return f"Anthropic returned an error ({ex.status_code}). Trying again in 10 minutes."
    return f"Claude couldn't write this one ({str(ex)[:120]}). The local AI wrote it instead."


def status():
    return {"installed": installed(), "model": MODEL, "error": _state["error"] if time.time() < _state["until"] else "",
            "last_ok": _state["last_ok"]}


def ask(api_key, prompt, schema=None):
    """One request -> the parsed JSON reply (same shape the local AI returns). `schema`: for something other than hooks."""
    import anthropic
    client = anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT)
    r = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema or _schema()}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",        # if a hook request is ever declined, Anthropic retries it on a fallback model
        messages=[{"role": "user", "content": prompt}],
    )
    if r.stop_reason == "refusal":
        raise RuntimeError("Claude declined to write captions for this clip")
    text = next((b.text for b in r.content if b.type == "text"), "")
    d = json.loads(text)
    with _lock:
        _state["last_ok"] = time.time()
        _state["error"] = ""
    return d


def test(api_key):
    """For the Settings page's Test button: a tiny request that proves the key works. -> (ok, message, seconds)"""
    t = time.time()
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=api_key, timeout=60)
        r = client.messages.create(model=MODEL, max_tokens=2000, output_config={"effort": "low"},
                                   messages=[{"role": "user", "content": "Reply with just the word: ready"}])
        reply = next((b.text for b in r.content if b.type == "text"), "").strip()[:40]
        with _lock:
            _state["until"] = 0.0
            _state["error"] = ""
        return True, reply or "ready", round(time.time() - t, 1)
    except Exception as ex:
        return False, describe(ex), round(time.time() - t, 1)
