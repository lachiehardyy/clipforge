"""What is SEEN in a clip, for writing and checking its hook (Lachie, 2026-12-22: "the whole point of a visual ai is to
examine whats happening then turn the visual into a engaging caption").

Look(clip) gives the hook writer and the check the same two things, each made once and only when asked for:
  * jpgs()  stills spread over the clip. Claude, on your own plan, looks at these itself.
  * text()  the built-in vision AI's description of them, one still at a time (it misses most of what happens when it
            gets several pictures at once). The built-in writer works from this.
They come from the finished clip, or, before it has been made, from the recording it will be cut from (fetched for the
render anyway and kept, so nothing is downloaded twice).
"""
import re
import subprocess
import tempfile
import traceback
from pathlib import Path

import db

SHOTS = 6
HEIGHT = 512
HOOK_GONE = 4.2        # seconds: the hook burned onto a finished clip has left the picture by then
MAX_TEXT = 900

STILL = ("This is a still from a video of a streamer or a podcast. Ignore any caption text on top of the picture. In one or two "
         "short sentences: what is the person doing, how do they look (laughing, shocked, angry, scared, bored...), who else is "
         "there and what are they doing, and what game, app or object can be seen? Only say what you can see. Don't guess "
         "anyone's name.")


def stills(path, start=0.0, length=None, n=SHOTS, height=HEIGHT):
    """n JPEGs spread evenly over [start, start + length] of a video, in order."""
    import engine
    if length is None:
        length = max(1.0, engine.probe(path)[2] - start)
    out = []
    with tempfile.TemporaryDirectory() as td:
        for k in range(n):
            o = Path(td) / f"{k}.jpg"
            subprocess.run([engine.ffmpeg(), "-v", "error", "-ss", f"{max(0.0, start + length * (k + 0.5) / n):.2f}", "-i", str(path),
                            "-frames:v", "1", "-vf", f"scale=-2:{height}", "-q:v", "4", "-y", str(o)], capture_output=True, timeout=60)
            if o.exists() and o.stat().st_size:
                out.append(o.read_bytes())
    return out


def of_file(path):
    """Stills of a finished clip, after the hook on it has gone (unless the clip is too short for that)."""
    import engine
    length = engine.probe(path)[2]
    start = HOOK_GONE if length > 3 * HOOK_GONE else 0.0
    return stills(path, start, length - start)


def before_render(proj, t0, t1, st=None):
    """Stills of [t0, t1] of the recording, for a clip that hasn't been made yet."""
    import footage
    import orchestrator
    import pipeline
    if proj.get("src_path"):
        path, off = pipeline.DATA / proj["src_path"], 0.0
    elif footage.have(proj["id"], t0 - 1.0, t1 + 1.0):
        path, off = footage.ensure(proj["id"], t0 - 1.0, t1 + 1.0, "final")
    else:                   # the same stretch the render asks for, so that finds it here
        cfg = orchestrator.config(st if st is not None else db.get_settings(proj["user_id"]))
        path, off = footage.ensure(proj["id"], t0 - cfg["ctx_before"], t1 + cfg["ctx_after"], "final",
                                   cancel=lambda: proj["id"] in pipeline._cancelled)
    return stills(path, t0 - off, t1 - t0)


def describe(jpgs, st):
    """The built-in vision AI's words for the stills, in order. '' when there is no vision AI."""
    import localai
    host, model = localai.pick(st, "vision")
    if not (host and model):
        return ""
    said = []
    for j in jpgs:
        one = str(localai.ask(host, model, STILL, images=[j], json_reply=False, temperature=0.1, max_tokens=80, timeout=240) or "")
        one = re.sub(r"\s+", " ", one).strip()[:240]
        if one and one not in said:
            said.append(one)
    each = MAX_TEXT // max(1, len(said)) - 4
    return " ".join(f"{k}) {s if len(s) <= each else s[:each].rsplit(' ', 1)[0] + '…'}" for k, s in enumerate(said, 1))


class Look:
    """What is seen in one clip. Never raises: with no picture there are simply no stills and no words."""

    def __init__(self, grab, st=None):
        self._grab, self._st = grab, st or {}
        self._jpgs = self._text = None

    def jpgs(self):
        if self._jpgs is None:
            try:
                self._jpgs = self._grab() or []
            except Exception:
                traceback.print_exc()
                self._jpgs = []
        return self._jpgs

    def text(self):
        if self._text is None:
            try:
                self._text = describe(self.jpgs(), self._st) if self.jpgs() else ""
            except Exception:
                traceback.print_exc()
                self._text = ""
        return self._text


def clip(c, st=None):
    """Look at a clip that is in ClipForge: its finished video, else the recording if it's already on the Mac."""
    import footage
    import pipeline
    path = Path(pipeline.DATA) / (c.get("file") or "")

    def grab():
        if c.get("file") and path.exists():
            return of_file(path)
        if footage.have(c["project_id"], c["t0"] - 1.0, c["t1"] + 1.0):
            return before_render(db.get_project(c["project_id"]), c["t0"], c["t1"], st)
        return []
    return Look(grab, st)


def coming(proj, c, st=None):
    """Look at a moment that is about to become a clip."""
    return Look(lambda: before_render(proj, c["start"], c["end"], st), st)


# ---------------------------------------------------------------- what a hook may take from it

_PEOPLE_WORDS = re.compile(r"\b(he|him|his|himself|she|her|hers|herself)\b", re.I)
# capitalised words that are fine to take from a picture: things, not people
_THINGS = set("""fortnite roblox minecraft gta valorant warzone fifa nba nfl ufc wwe chess geoguessr pokemon mario zelda
among us call duty rocket league apex legends overwatch elden ring counter-strike cs2 clash royale brawl stars
youtube twitch kick tiktok discord instagram twitter snapchat spotify netflix google amazon uber playstation xbox nintendo
grinch santa christmas halloween spider-man spiderman batman joker tesla lamborghini ferrari bmw nike mcdonald's
american british japanese chinese english spanish french""".split())


def facts(text, known=""):
    """The seen words that count as "in the clip" when a hook is checked. Never the name of a person: a face is no proof of
    who it is, so a capitalised word only stays when it's already in `known` (the transcript, the streamer, the guests) or
    is a game, app or thing. Not he/she either, for the same reason."""
    import captions
    have = set(re.findall(r"[a-z0-9'-]+", (known or "").lower()))

    def keep(m):
        w = m.group(0)
        low = re.sub(r"'s$", "", w.lower().replace("’", "'"))
        ok = low in have or low in _THINGS or low in captions.STOP or low in captions._STARTERS or captions.RISKY.fullmatch(low)
        return w if ok else " "
    out = re.sub(r"\b[A-Z][\w'’-]*", keep, _PEOPLE_WORDS.sub(" ", text or ""))
    return re.sub(r"\s+", " ", out).strip()
