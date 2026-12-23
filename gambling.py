"""Keeps gambling off your channels, for every creator.

Lachie, 2026-12-22, after YouTube age-restricted three Adin Ross clips: "if gambling is involved state it is for over 18
or do not post it at all". Not posting is what ClipForge does, because it can't do the other one properly: YouTube's age
setting can't be set when uploading from an app (only by hand in YouTube Studio), "18+" in a title doesn't count, and
a clip showing a casino site Google hasn't approved can be removed whatever its age setting is. TikTok doesn't allow
marketing gambling at all.

What counts:
  1. Words: in the clip, its hook, caption or post title, or in the stream's title.
  2. The stream around it: gambling talk close to the clip, or all through the stream. Streamers rarely say "slots"
     while playing them, and a casino's sign can hang on the wall for the whole stream.
  3. The picture: the vision AI is asked about stills of the finished clip (look()).

why() answers from the words alone and is quick. state() adds the picture. publishing.start asks for every upload, so
nothing gets past it, whichever button or schedule it came from; triage.py takes blocked clips out of the Review Queue.
"""
import json
import re
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path

import db

V = 2                     # bump when look() changes, so old answers are done again
RETRY = 1800              # the vision AI didn't answer: try again after this
NEAR = 300                # seconds either side of the clip that count as "around it"
NEAR_HITS = 3             # this many gambling words around the clip
STREAM_HITS, STREAM_RATE = 8, 10      # all through the stream: at least this many, and at least this many an hour
SHOTS = 5                 # stills the vision AI looks at

SITES = (r"rain ?bets?(?:\.com)?|rain ?bats?|stake\.(?:com|us)|roobet|duel ?bits|shuffle\.com|gamdom|bc\.game|rollbit|"
         r"csgo ?(?:roll|empire|500)|chicken\.gg|clash\.gg|draft ?kings|fan ?duel|prize ?picks|bet365|bet ?mgm|polymarket|kalshi")
# hardly ever said about anything else
STRONG = re.compile(rf"\b(gambling|gamblers?|casinos?|blackjack|roulette|baccarat|slot machines?|online slots|bonus (?:buys?|hunts?)|"
                    rf"free spins|sports ?books?|sports ?betting|parlays?|craps table|hit or (?:stay|stand)|{SITES})(?!\w)", re.I)
# enough inside the clip itself, but too common in games and chat to judge a whole stream by
IN_CLIP = re.compile(r"\b(gambl(?:e|es|ed)|max wins?|jackpots?|wager(?:s|ed|ing)?|poker(?! face)|place your bets|all bets|"
                     r"(?:bet|betting) (?:\$ ?\d[\d,.]*k?|\d[\d,.]* ?(?:k|grand|dollars|bucks)|a (?:hundred|thousand|grand|band|rack|mil))|playing slots|slots stream|"
                     r"spin the reels?|bonus round|the dealer (?:has|had|got|busts?))(?!\w)", re.I)
TITLE = re.compile(r"\b(slots?)\b", re.I)          # in a stream's title only

_busy = threading.Event()
_words = {}               # project id -> (file time, [(seconds, word)], length in hours)


# ---------------------------------------------------------------- words

def _hit(text, *rx):
    for r in rx:
        m = r.search(text or "")
        if m:
            return m.group(0)
    return None


def _cap_text(c):
    try:
        cap = json.loads(c.get("cap") or "null") or {}
    except ValueError:
        cap = {}
    return " . ".join(str(x) for x in (c.get("title"), cap.get("title"), cap.get("main"), cap.get("post_title"),
                                       " ".join(cap.get("tags") or [])) if x)


def _stream_words(pid):
    """Where gambling words are said in a recording: ([seconds], hours of recording)."""
    import pipeline
    f = pipeline.project_dir(pid) / "transcript.json"
    try:
        when = f.stat().st_mtime
        if (_words.get(pid) or (None,))[0] != when:
            words = json.loads(f.read_text())
            text, starts = "", []
            for w in words:
                starts.append((len(text), w["s"]))
                text += w["w"].strip() + " "
            hits, k = [], 0
            for m in STRONG.finditer(text):
                while k + 1 < len(starts) and starts[k + 1][0] <= m.start():
                    k += 1
                hits.append(starts[k][1])
            if len(_words) > 200:
                _words.clear()
            _words[pid] = (when, hits, (words[-1]["e"] - words[0]["s"]) / 3600 if words else 0)
        return _words[pid][1:]
    except (OSError, ValueError, KeyError, TypeError):
        return [], 0


def why_stream(proj):
    """Why nothing from this recording can be posted, or None."""
    if not proj:
        return None
    titles = [proj.get("title")]
    if proj.get("stream_id"):
        s = db.q("SELECT title FROM streams WHERE id=?", (proj["stream_id"],), one=True)
        titles.append((s or {}).get("title"))
    pids = [proj["id"]]
    if proj.get("live_session"):          # caught live: each moment is its own small recording, so look at all of them
        s = db.q("SELECT title FROM live_sessions WHERE id=?", (proj["live_session"],), one=True)
        titles.append((s or {}).get("title"))
        pids = [r["id"] for r in db.q("SELECT id FROM projects WHERE live_session=?", (proj["live_session"],))]
    for t in titles:
        w = _hit(t, STRONG, TITLE)
        if w:
            return f"the stream's title says \"{w}\""
    n = hours = 0
    for pid in pids:
        h, d = _stream_words(pid)
        n, hours = n + len(h), hours + d
    if n >= STREAM_HITS and n / max(hours, 0.25) >= STREAM_RATE:
        return "there's gambling all through the stream"
    return None


def why(c, proj=None):
    """Why this clip counts as gambling, from the words and any earlier look at the picture. None when it doesn't."""
    if not c:
        return None
    w = _hit((c.get("transcript") or "") + " . " + _cap_text(c), STRONG, IN_CLIP)
    if w:
        return f"\"{w}\" is in the clip or its caption"
    proj = proj or db.get_project(c["project_id"])
    s = why_stream(proj)
    if s:
        return s
    if proj and c.get("t0") is not None:
        near = [t for t in _stream_words(proj["id"])[0] if c["t0"] - NEAR <= t <= (c.get("t1") or c["t0"]) + NEAR]
        if len(near) >= NEAR_HITS:
            return "they're gambling around this moment in the stream"
    k = seen(c)
    return f"the picture shows {k['what']}" if k and k.get("yes") else None


# ---------------------------------------------------------------- the picture

PROMPT = ("Does this picture show gambling: a casino table with a dealer, slot machine reels, roulette, a betting website or "
          "a casino logo? Reply as JSON only: {\"gambling\": true or false, \"what\": \"...\"}")

DESCRIBE = "Describe this picture in two short sentences. Name any game, website or logo you can see."
GAME = "What game or website is on the screen in this picture? Answer in one short sentence."
TABLE = ("Is there a card table with a dealer, slot machine reels, or a list of casino games on a computer screen in this "
         "picture? Say yes or no, then say where it is.")


def seen(c):
    """The vision AI's answer about this version of the clip, or None if it hasn't looked."""
    try:
        k = json.loads(c.get("gambling") or "null")
    except ValueError:
        return None
    return k if k and k.get("v") == V and k.get("file") == c.get("file") else None


def _shots(c, path):
    """Stills spread over the clip, big enough to make out a game or website shown in part of the picture."""
    import engine
    d = max(1.0, (c.get("t1") or 0) - (c.get("t0") or 0))
    out = []
    with tempfile.TemporaryDirectory() as td:
        for k in range(SHOTS):
            o = Path(td) / f"{k}.jpg"
            subprocess.run([engine.ffmpeg(), "-v", "error", "-ss", f"{d * (k + 0.5) / SHOTS:.2f}", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=-2:768", "-q:v", "3", "-y", str(o)], capture_output=True, timeout=60)
            if o.exists() and o.stat().st_size:
                out.append(o.read_bytes())
    return out


def _yes(r):
    v = (r or {}).get("gambling")
    if isinstance(v, str):
        v = v.strip().lower()
        return True if v in ("true", "yes") else False if v in ("false", "no") else None
    return v if isinstance(v, bool) else None


def _sure(jpg, ask):
    """A still the AI said yes to is asked about in other words. The small vision AI says yes to colourful pictures that
    aren't gambling (a purple video call, a neon arcade game), sometimes on most stills of a clip, but then calls them
    what they are here. On real casino clips at least 2 stills are recognised here too."""
    return (str(ask(jpg, TABLE)).strip().lower().startswith("yes") or
            any(_hit(ask(jpg, q), STRONG, IN_CLIP) for q in (GAME, DESCRIBE)))


def look(c, st=None, ask=None):
    """Ask the vision AI about stills of the finished clip, one at a time, and remember the answer on the clip.
    -> the answer. `ask` replaces the AI in tests."""
    import localai
    import pipeline
    res = {"v": V, "file": c.get("file"), "at": time.time(), "yes": None, "what": ""}
    if ask is None:
        host, model = localai.pick(st if st is not None else db.get_settings(_owner(c)), "vision")
        if host and model:
            ask = lambda jpg, q: localai.ask(host, model, q, images=[jpg], json_reply=q == PROMPT, temperature=0.1, max_tokens=80,
                                             timeout=240)
    path = Path(pipeline.DATA) / (c.get("file") or "")
    try:
        jpgs = _shots(c, path) if ask and c.get("file") and path.exists() else []
        answers, yes = 0, []
        for j in jpgs:
            r = ask(j, PROMPT)
            y = _yes(r)
            answers += y is not None
            if y:
                yes.append(j)
                res["what"] = res["what"] or str(r.get("what") or "").strip()[:120]
        res["n"] = len(yes)
        if any(_sure(j, ask) for j in yes):
            res.update(yes=True, what=res["what"] or "a casino or betting site")
        elif jpgs and answers == len(jpgs):      # "no" only when every still got a clear answer
            res["yes"] = False
    except Exception:
        traceback.print_exc()           # busy or stopped: looked at again later
    db.update("clips", c["id"], gambling=json.dumps(res))
    return res


def _owner(c):
    r = db.q("SELECT user_id FROM projects WHERE id=?", (c["project_id"],), one=True)
    return r["user_id"] if r else None


def _can_look(st):
    import localai
    return all(localai.pick(st, "vision"))


def state(c, st):
    """For anything that posts by itself: ("block", why), ("wait", why) while the picture hasn't been checked, or ("ok", "").
    Without a vision AI only the words can be checked."""
    w = why(c)
    if w:
        return "block", w
    k = seen(c)
    if (k and k.get("yes") is False) or not _can_look(st):
        return "ok", ""
    return "wait", "Checking the picture for gambling"


def may_post(c, st, now=None):
    """state() == ok. When the picture still has to be checked, that starts in the background (one clip at a time)."""
    s = state(c, st)[0]
    if s == "wait":
        k = seen(c)
        if (not k or (now or time.time()) - k["at"] >= RETRY) and not _busy.is_set():
            _busy.set()
            threading.Thread(target=_look_bg, args=(c["id"], st), daemon=True, name="gambling-look").start()
    return s == "ok"


def _look_bg(cid, st):
    try:
        c = db.get_clip(cid)
        if c:
            look(c, st)
    except Exception:
        traceback.print_exc()
    finally:
        _busy.clear()
        import instant
        instant.soon(cid)


def refusal(c):
    """What you're told when an upload is refused, or None."""
    w = why(c)
    return (f"Not posted: this clip has gambling in it ({w}). YouTube and TikTok restrict or remove gambling, so ClipForge "
            "never uploads it.") if w else None
