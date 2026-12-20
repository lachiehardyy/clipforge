"""Editing styles: how a clip is edited, by the kind of creator it comes from.

The best clipping channels (WClipMedia, Worthy Streamers and the like) don't edit everything the same way. A Kai Cenat
or IShowSpeed clip gets one or two big words at a time in the middle of the screen, a quick punch-in on the reaction and
the odd sound effect on the payoff. A podcast clip gets clean, calmer captions, a slow push-in on the line that lands,
and no sound effects at all. This module decides which of those a clip gets (its "recipe"), and turns the recipe into
exact moments in the clip: where to zoom, where a sound effect goes and which words are highlighted.

Categories: streamer | podcast | irl | other. Every recipe is subtle on purpose: a zoom or a sound effect only where
something happens (the payoff, a laugh, a scream), never on a timer.
"""
import re

CATEGORIES = ("streamer", "podcast", "irl", "other")
LABELS = {"streamer": "Streamer", "podcast": "Podcast", "irl": "IRL", "other": "Other creators"}

# caption: the caption look (engine.CAPTION_STYLES). zoom: how many punch-ins at most, how far, and what kind
# ("punch" = a quick zoom on a reaction that eases back out; "push" = a slow push-in on the line that lands).
# sfx: how many sound effects at most (0 = none). tags: show *LAUGHS* style tags for laughs in the transcript.
RECIPES = {
    "streamer": {"caption": "punch", "zoom_max": 4, "zoom": "punch", "zoom_z": 1.18, "sfx_max": 3, "tags": True,
                 "speakers": True},
    "irl":      {"caption": "punch", "zoom_max": 2, "zoom": "punch", "zoom_z": 1.12, "sfx_max": 1, "tags": True,
                 "speakers": True},
    "podcast":  {"caption": "clean", "zoom_max": 2, "zoom": "push", "zoom_z": 1.07, "sfx_max": 0, "tags": False,
                 "speakers": True},
    "other":    {"caption": "bold", "zoom_max": 2, "zoom": "punch", "zoom_z": 1.10, "sfx_max": 0, "tags": True,
                 "speakers": True},
}

_PODCAST_PROFILES = {"podcast", "storytelling", "education", "tutorial", "debates"}
_STREAMER_PROFILES = {"gaming", "reactions", "genz_comedy", "challenges"}
_PODCAST_TITLE = re.compile(r"\b(podcast|pod|episode|ep\.?\s*\d+|experience\s*#?\d*|#\d{2,4}\b|interview|show\b|"
                            r"bad friends|flagrant|impaulsive|full send|h3|no jumper|fresh ?& ?fit|club shay)", re.I)
_IRL_TITLE = re.compile(r"\b(irl|vlog|travel|trip|outside|walk(ing)?|in public|tour|day in|subway|airport|mall|"
                        r"japan|china|korea|europe|africa|street)\b", re.I)
PODCASTERS = {"Joe Rogan", "Theo Von", "Bobby Lee", "Andrew Santino", "Bad Friends"}


def category(profile_key=None, creator_name="", title="", creator_niche=None, text=""):
    """The kind of content a clip is, from what's known about where it came from. -> one of CATEGORIES."""
    import captions
    who = captions._canon(creator_name or "") if creator_name else None
    t = " ".join(str(x or "") for x in (title, creator_name))
    if who in PODCASTERS or creator_niche == "podcast" or _PODCAST_TITLE.search(t):
        return "podcast"
    if _IRL_TITLE.search(t) or creator_niche in ("vlog", "irl", "travel"):
        return "irl"
    if who or profile_key in _STREAMER_PROFILES or creator_niche in ("gaming", "trading", "reaction", "comedy"):
        return "streamer"
    if profile_key in _PODCAST_PROFILES:
        return "podcast"
    return "other"


def recipe(cat, overrides=None):
    """The editing recipe for a category, with anything learned from your results laid over it."""
    r = dict(RECIPES.get(cat) or RECIPES["other"], category=cat if cat in RECIPES else "other")
    for k, v in (overrides or {}).items():
        if k in r:
            r[k] = v
    return r


# ---------------------------------------------------------------- what gets highlighted

_STOP = set("""a an the and or but so to of in on at for with from by is are was were be been being am i me my you your
he she it we they them his her its our their this that these those there here what which who whom whose when where why
how not no yes do does did done have has had just like really very gonna wanna gotta got get go going went come came
okay ok yeah yo uh um oh ah all any some more most one two can could would should will shall may might must than then
too also into out up down over about if as because im i'm you're it's that's he's she's we're they're don't didn't
doesn't can't won't isn't aren't wasn't weren't bro man dude""".split())
_MONEY = re.compile(r"^\$?\d[\d,.]*(k|m|grand|million|thousand|dollars?|bucks)?$", re.I)
_PUNCH = re.compile(r"^(no+|what+|why+|stop+|bro+|yo+|nah+|wait|insane|crazy|wild|wtf|omg|goat(ed)?|cooked|fraud|"
                    r"lying|capping|cap|never|nobody|everybody|everyone|always|literally|actually|seriously|"
                    r"dead|deadass|fire|trash|w|l|ratio|gg|run|help)$", re.I)
_LAUGH_TAG = re.compile(r"^[\[(*]\s*(laugh\w*|laughter|chuckl\w*|giggl\w*)\s*[\])*]$", re.I)
_OTHER_TAG = re.compile(r"^[\[(*]\s*([a-z ]{3,20})\s*[\])*]$", re.I)


def _bare(w):
    return re.sub(r"[^\w$'%]", "", str(w or "")).lower()


def tag_for(word):
    """A transcript annotation like "[laughs]" or "(screaming)" as an on-screen tag ("*LAUGHS*"), else None."""
    w = str(word or "").strip()
    if _LAUGH_TAG.match(w):
        return "*LAUGHS*"
    m = _OTHER_TAG.match(w)
    if m and m.group(1).strip().lower() in ("screaming", "screams", "yelling", "gasps", "gasp", "sighs", "crying", "cheering",
                                            "applause", "music", "silence"):
        word = m.group(1).strip().upper()
        return None if word in ("MUSIC", "SILENCE") else f"*{word}*"
    return None


def emphasis(words, payoff_t=None, names=(), max_share=0.18):
    """Indexes of the words worth highlighting: the key word of the line that lands, names, money and numbers,
    shouted words and short punch words. Never so many that nothing stands out (about one word in six at most), and
    never two in a row."""
    if not words:
        return set()
    names_l = {n.lower() for n in names or () if n}
    score = {}
    for i, w in enumerate(words):
        raw = str(w.get("w", ""))
        b = _bare(raw)
        if not b or tag_for(raw):
            continue
        s = 0
        if b in names_l or any(b == n.split()[0] for n in names_l):
            s = max(s, 3)
        if _MONEY.match(b) and any(ch.isdigit() for ch in b):
            s = max(s, 3)
        if raw.rstrip('"\'').endswith("!") and b not in _STOP:
            s = max(s, 2)
        if _PUNCH.match(b) and (raw.rstrip('"\'').endswith(("!", "?")) or len(words) < 40):
            s = max(s, 2)
        letters = re.sub(r"[^A-Za-z]", "", raw)
        if len(letters) >= 3 and letters.isupper():
            s = max(s, 2)
        if s:
            score[i] = s
    if payoff_t is not None:          # the line that lands: its strongest word
        near = [i for i, w in enumerate(words) if payoff_t - 0.4 <= float(w.get("s", 0)) <= payoff_t + 2.5]
        cands = [i for i in near if _bare(words[i]["w"]) not in _STOP and len(_bare(words[i]["w"])) >= 3]
        if cands:
            best = max(cands, key=lambda i: (score.get(i, 0), len(_bare(words[i]["w"]))))
            score[best] = max(score.get(best, 0), 4)
    cap = max(1, int(len(words) * max_share))
    out = set()
    for i in sorted(score, key=lambda i: (-score[i], i)):
        if len(out) >= cap:
            break
        if i - 1 in out or i + 1 in out:
            continue
        out.add(i)
    return out


# ---------------------------------------------------------------- zooms and sound effects

def plan(r, words, start, end, payoff_t=None, peak_t=None, loud=None, remap=None):
    """Where the zooms and sound effects go, for a clip of source seconds [start, end].
    words: the clip's words (source seconds). loud: (dB per frame, first frame's time, frame length) or None.
    remap: source seconds -> seconds in the finished clip (jump cuts); None = t - start.
    -> {"zooms": [{"a", "b", "z", "kind", "why"}], "sfx": [{"t", "name", "vol"}]} in the finished clip's seconds."""
    to_out = remap or (lambda t: t - start)
    out_end = to_out(end + 0.5)
    cands = []          # (priority, source t, why)
    pay = payoff_t if payoff_t is not None and start + 1.0 <= payoff_t <= end + 0.3 else None
    if pay is None and peak_t is not None and start + 1.0 <= peak_t <= end + 0.3:
        pay = peak_t
    if pay is not None:
        cands.append((3, pay, "payoff"))
    for w in words or []:
        raw = str(w.get("w", ""))
        b = _bare(raw)
        t = float(w.get("s", 0))
        if tag_for(raw) or re.match(r"^(ha){2,}h?$|^lmf?ao+$", b):
            cands.append((2, t, "laugh"))
        elif raw.rstrip('"\'').endswith("!") and _PUNCH.match(b):
            cands.append((2, t, "reaction"))
    spikes = []
    if loud:
        db, t0, frame = loud
        try:
            import numpy as np
            a = np.asarray(db, dtype=float)
            if len(a) > 20:
                speech = float(np.percentile(a[a > -60], 60)) if (a > -60).any() else -30.0
                k = max(1, int(0.25 / frame))
                sm = np.convolve(a, np.ones(k) / k, mode="same")
                hot = np.where(sm > speech + 7.0)[0]
                last = -99.0
                for idx in hot:
                    t = t0 + idx * frame
                    if t - last >= 3.0:
                        spikes.append(t)
                        last = t
        except Exception:
            spikes = []
    for t in spikes:
        cands.append((1, t, "loud"))
    zooms = []
    taken = []
    for pr, t, why in sorted(cands, key=lambda c: (-c[0], c[1])):
        if len(zooms) >= int(r.get("zoom_max") or 0):
            break
        if not (start + 1.2 <= t <= end + 0.2):
            continue
        if any(abs(t - u) < 4.0 for u in taken):
            continue
        a = to_out(t) - 0.05
        if r.get("zoom") == "push":
            # slow push-in through the line, then ease back out
            a0 = max(0.0, to_out(t) - 1.2)
            zooms.append({"a": round(a0, 3), "b": round(min(out_end, to_out(t) + 2.6), 3), "z": r["zoom_z"], "kind": "push",
                          "why": why})
        else:
            hold = 2.0 if why == "payoff" else 1.4
            zooms.append({"a": round(max(0.0, a), 3), "b": round(min(out_end, a + hold), 3), "z": r["zoom_z"],
                          "kind": "punch", "why": why})
        taken.append(t)
    zooms = [z for z in zooms if z["b"] - z["a"] >= 0.5]
    zooms.sort(key=lambda z: z["a"])
    sfx = []
    n = int(r.get("sfx_max") or 0)
    if n:
        for z in sorted(zooms, key=lambda z: (z["why"] != "payoff", z["a"])):
            if len(sfx) >= n:
                break
            if z["a"] < 0.6:
                continue
            if z["why"] == "payoff":
                sfx.append({"t": round(z["a"], 3), "name": "boom", "vol": 0.30})
            else:
                sfx.append({"t": round(max(0.0, z["a"] - 0.18), 3), "name": "whoosh", "vol": 0.22})
        sfx.sort(key=lambda s: s["t"])
    return {"zooms": zooms, "sfx": sfx}


def zoom_expr(zooms):
    """ffmpeg expression for the zoom factor at time t (1 = no zoom). Punches ease in over 0.12 s and out over 0.25 s;
    pushes ramp slowly in, then ease out over 0.4 s."""
    terms = []
    for z in zooms or []:
        a, b, amt = float(z["a"]), float(z["b"]), float(z["z"]) - 1.0
        if amt <= 0 or b <= a:
            continue
        if z.get("kind") == "push":
            rise = max(0.3, b - a - 0.4)
            env = f"clip((t-{a:.3f})/{rise:.3f},0,1)*clip(({b:.3f}-t)/0.4,0,1)"
        else:
            env = f"clip((t-{a:.3f})/0.12,0,1)*clip(({b:.3f}-t)/0.25,0,1)"
        terms.append(f"{amt:.3f}*{env}")
    return "1+" + "+".join(terms) if terms else None


def zoom_filter(zooms, w, h, cy=0.42):
    """A filter chain that zooms a w x h picture in and out at the planned times and keeps it w x h.
    cy: where the zoom centres vertically (faces sit a little above the middle)."""
    ex = zoom_expr(zooms)
    if not ex:
        return None
    return (f"scale=w='trunc({w}*({ex})/2)*2':h='trunc({h}*({ex})/2)*2':eval=frame,"
            f"crop={w}:{h}:x='(iw-ow)/2':y='(ih-oh)*{cy:.2f}'")
