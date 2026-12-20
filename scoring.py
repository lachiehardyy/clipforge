"""
Virality scoring.

Every candidate clip gets four sub-scores (0-100) and a weighted total (0-100):

  Hook   - does the first few seconds grab attention?
  Flow   - does it start/end cleanly, with good pacing and few fillers?
  Value  - is there something to learn, a story, or a payoff?
  Trend  - does it touch topics people are searching/talking about right now?

These are transcript-based estimates, not a guarantee of views. An optional local LLM
(Ollama) can be blended in for a second opinion.
"""
import json
import re
import time
import urllib.request
from pathlib import Path

import localai

DEFAULT_TRENDS = """
kai cenat
ishowspeed
speed
adin ross
sidemen
mrbeast
ksi
drake
kanye
trump
ronaldo
messi
ufc
wwe
fanum tax
rizz
aura
artificial intelligence
chatgpt
openai
elon musk
bitcoin
crypto
billionaire
millionaire
side hustle
passive income
world record
caught on camera
giveaway
challenge
reaction
tier list
speedrun
rage quit
clutch
tiktok
youtube
viral
subscribers
algorithm
streamer
twitch
kick
podcast
interview
relationship
dating
red flag
mental health
productivity
morning routine
gym
workout
protein
sleep
diet
inflation
recession
rent
college
career
job interview
""".strip().splitlines()


# ---------------------------------------------------------------- trends

def get_trends(data_dir, geo="US", refresh=True):
    """Evergreen topic list + today's Google Trends titles (cached 12h, best effort)."""
    data_dir = Path(data_dir)
    terms = {t.strip().lower() for t in DEFAULT_TRENDS}
    custom = data_dir / "trends.txt"
    if not custom.exists():
        custom.write_text("# One topic per line. Add names/topics you want to boost.\n", encoding="utf-8")
    for line in custom.read_text(encoding="utf-8").splitlines():
        line = line.strip().lower()
        if line and not line.startswith("#"):
            terms.add(line)

    cache = data_dir / "trends_cache.json"
    live = []
    try:
        if cache.exists():
            c = json.loads(cache.read_text())
            if c.get("geo") == geo and time.time() - c.get("t", 0) < 12 * 3600:
                live = c.get("terms", [])
                refresh = False
    except Exception:
        pass
    if refresh:
        try:
            req = urllib.request.Request(f"https://trends.google.com/trending/rss?geo={geo}",
                                         headers={"User-Agent": "Mozilla/5.0"})
            xml = urllib.request.urlopen(req, timeout=6).read().decode("utf-8", "ignore")
            titles = re.findall(r"<item>.*?<title>(.*?)</title>", xml, re.S)
            live = [re.sub(r"<!\[CDATA\[|\]\]>", "", t).strip().lower() for t in titles][:40]
            cache.write_text(json.dumps({"geo": geo, "t": time.time(), "terms": live}))
        except Exception:
            live = []
    terms.update(t for t in live if len(t) >= 4)
    return sorted(terms)


def trend_regex(terms):
    terms = [t for t in terms if len(t) >= 3]
    if not terms:
        return None
    terms.sort(key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(t) for t in terms) + r")\b", re.I)


# ---------------------------------------------------------------- what makes a clip (streamer / Gen Z style)
#
# Built from how viral stream clips actually work: a set-up, a provocation, then an over-the-top reaction (Speed,
# Kai and Adin clips are mostly this); chaos and stunts with a consequence; celebrity crossovers; embarrassing or
# self-inflicted fails; catchphrases; money on the line; betrayal / redemption arcs. A clip should start at the
# beat, never mid-sentence, hit its payoff early and end on the reaction.

def _rx(words):
    return re.compile(r"(?<![a-z'])(?:" + "|".join(words) + r")(?![a-z'])", re.I)


REACT_RE = _rx([
    r"no way", r"bro+", r"bruh+", r"ayo+", r"yo+", r"what the", r"what is this", r"are you serious", r"are you kidding",
    r"oh my god", r"omg", r"oh my gosh", r"holy", r"dude", r"nah+", r"hold on", r"wait+", r"chat", r"is this real",
    r"i can'?t", r"i'?m dead", r"no no( no)*", r"let'?s go+", r"sheesh+", r"wow+", r"shut up", r"get out", r"you'?re lying",
    r"i swear", r"on god", r"deadass", r"bro what", r"ain'?t no way", r"what are you doing", r"stop it", r"not again",
    r"you did not", r"he did not", r"she did not", r"why would you", r"what the hell", r"what the heck", r"what the f\w*",
    r"are you (crazy|insane|stupid|dumb)", r"i'?m done", r"i quit", r"i'?m crying", r"i'?m screaming", r"help+",
    r"oh no+", r"uh oh", r"yikes", r"bro is", r"crazy", r"insane", r"unbelievable", r"wild", r"nuts", r"lowkey",
])
GENZ_RE = _rx([
    r"cooked", r"cook(ing)?", r"crash(ing|ed)? out", r"aura", r"rizz\w*", r"sigma", r"skibidi", r"ohio", r"gyat+", r"fanum",
    r"no cap", r"cap", r"sus", r"bussin", r"mid", r"delulu", r"the ick", r"glaz\w+", r"slay", r"based", r"cringe",
    r"brain ?rot", r"opps?", r"goated?", r"locked in", r"lock in", r"moggin\w*", r"looksmax\w*", r"chopped", r"tuff",
    r"twin", r"fr fr", r"fr", r"ts pmo", r"sybau", r"we'?re so back", r"it'?s over", r"ratio", r"w", r"l", r"diff",
    r"baddie", r"npc", r"main character", r"touch grass", r"ragebait\w*", r"rage ?bait\w*", r"tweaking", r"he'?s tweaking",
    r"crashout", r"6-?7", r"six seven", r"edging", r"pookie", r"bet", r"fire", r"peak", r"pull up", r"step",
])
LAUGH_RE = _rx([r"ha(ha)+h?", r"he(he)+", r"lol+", r"lmao+", r"lmfao", r"i'?m dying", r"i'?m crying", r"that'?s funny", r"so funny",
                r"hilarious", r"laughing", r"i can'?t breathe", r"stop it"])
CONFLICT_RE = _rx([
    r"beef", r"diss\w*", r"fight\w*", r"slap\w*", r"banned?", r"exposed?", r"called out", r"caught", r"liar", r"lying",
    r"snitch\w*", r"rage\w*", r"tilt\w*", r"mad", r"angry", r"scam\w*", r"robbed", r"stole\w*", r"arrest\w*", r"police",
    r"cops?", r"fired", r"cheat\w*", r"betray\w*", r"disrespect\w*", r"threat\w*", r"hate", r"clown", r"trash", r"stupid",
    r"idiot", r"shut up", r"get out", r"kick(ed)? (him|her|them) out", r"argu\w+",
])
MONEY_RE = re.compile(r"\$\s?\d[\d,.]*\s?(k|m|b)?\b|\b\d[\d,.]*\s?(k|m|grand|million|thousand|billion|bucks|dollars|g)\b|"
                      r"\b\w+ (thousand|million|billion|grand)( dollars| bucks)?\b|\b(all in|all-in|jackpot|liquidat\w+|margin call|blew|wiped|lost everything|bet(ting)? (it|everything))\b", re.I)
BORING_RE = _rx([
    r"subscribe", r"like and", r"follow me", r"thanks? for the", r"thank you for the", r"gifted", r"gift sub", r"welcome (in|back|to)",
    r"what'?s up (chat|guys|everybody)", r"good (morning|evening|night)", r"donat\w+", r"tts", r"sponsor\w*", r"promo code",
    r"use code", r"link in", r"discord", r"let me check chat", r"give me a (second|sec|minute)", r"brb", r"one sec(ond)?",
    r"can you hear me", r"is my mic", r"audio", r"settings", r"loading", r"inventory", r"menu", r"update",
])
STYLE_HINTS = {          # words in the creator's brief that turn a kind of moment up
    "laugh": re.compile(r"funn|laugh|humou?r|comed|joke|hilari|lol|meme", re.I),
    "conflict": re.compile(r"rage|angry|mad|argu|fight|beef|drama|roast|disrespect|heated|clash|confront", re.I),
    "react": re.compile(r"shock|crazy|insane|wild|react|scream|hype|loud|omg|unexpected|surpris|jumpscare|scare|fail", re.I),
    "money": re.compile(r"money|trad|bet|gambl|win|loss|lose|profit|stake|casino|crypto|stock|chart|liquid", re.I),
}
BRIEF_STOP = set("""clip clips moment moments video videos stream streams streamer streamers creator content looking want need find
funny viral good best great show showing show shows that this with from have into more most very really some any all
make makes made get gets getting like likes love loves please would could should around about when where which who whom
things thing stuff kind kinds type types parts part bits bit scenes scene one two three ones also only just than then
them they their there here been being does doing done each every else even ever first last next other over under such
avoid dont don't not without never skip ignore""".split())
WEAK_START = re.compile(r"^(and|but|so|because|or|which|then|also|anyway|yeah|okay|um|uh|like)\b", re.I)
PRONOUN_START = re.compile(r"^(he|she|it|they|that|this|those|these|him|her|them)\b", re.I)
OPENERS = ("what", "why", "how", "who", "did you", "do you", "have you", "imagine", "listen", "wait", "bro", "yo", "no way",
           "are you", "you", "look", "hold on", "chat")
FILLER_RE = re.compile(r"\b(um+|uh+|erm|you know|i mean|kind of|sort of)\b", re.I)


def parse_brief(text):
    """What the creator asked for -> terms to look for, terms to avoid, and which kinds of moment to turn up."""
    text = (text or "").strip()
    out = {"want": [], "avoid": [], "style": {k: 1.0 for k in STYLE_HINTS}, "text": text}
    if not text:
        return out
    for k, rx in STYLE_HINTS.items():
        if rx.search(text):
            out["style"][k] = 1.8
    from captions import STOP
    for seg in re.split(r"[\n.;!?,]+|\bbut\b", text):
        low = seg.lower()
        avoid = bool(re.search(r"\b(avoid|don'?t|do not|dont|skip|ignore|never|no more|without|not interested|remove|exclude)\b", low))
        for q in re.findall(r"[\"“']([^\"”']{3,60})[\"”']", seg):
            out["avoid" if avoid else "want"].append(q.strip().lower())
        rest = re.sub(r"[\"“'][^\"”']*[\"”']", " ", low)
        for w in re.findall(r"[a-z0-9][a-z0-9'\-]{2,}", rest):
            if w in BRIEF_STOP or w in STOP or w in STYLE_HINTS or STYLE_HINTS["laugh"].match(w) or STYLE_HINTS["react"].match(w) \
                    or STYLE_HINTS["conflict"].match(w) or STYLE_HINTS["money"].match(w):
                continue
            (out["avoid"] if avoid else out["want"]).append(w)
    for k in ("want", "avoid"):
        seen, uniq = set(), []
        for t in out[k]:
            if t not in seen:
                seen.add(t)
                uniq.append(t)
        out[k] = uniq[:40]
    return out


def _term_re(terms):
    terms = [t for t in terms if t]
    if not terms:
        return None
    terms = sorted(set(terms), key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(t) + r"(?:s|es)?" for t in terms) + r")(?![a-z0-9])", re.I)


# ---------------------------------------------------------------- timeline: how "hot" is each second

def build_timeline(words, energy, style=None, t_end=None, signals=None):
    """Per-second excitement from what is said (reaction words, slang, laughs, money, conflict, exclamations) and how
    loud it is (yelling / sudden spikes against the speaker's own baseline). Returns dict of numpy arrays.
    `signals` are a clip profile's extra kinds of moment (see clip_profiles.py); each gets its own array in out["signals"]."""
    import bisect
    import numpy as np
    style = style or {}
    n = int((t_end if t_end is not None else (words[-1]["e"] if words else 0)) + 2)
    text_heat = np.zeros(n)
    laugh = np.zeros(n)
    money = np.zeros(n)
    conflict = np.zeros(n)
    react = np.zeros(n)
    genz = np.zeros(n)
    boring = np.zeros(n)
    talk = np.zeros(n)
    sig = {s.uid: np.zeros(n) for s in (signals or [])}
    if words:
        parts, starts, pos = [], [], 0
        for w in words:
            starts.append(pos)
            parts.append(w["w"])
            pos += len(w["w"]) + 1
        full = " ".join(parts)

        def mark(rx, arr, weight):
            if not rx:
                return
            for m in rx.finditer(full):
                i = max(0, bisect.bisect_right(starts, m.start()) - 1)
                t = int(words[i]["s"])
                if 0 <= t < n:
                    arr[t] += weight
        mark(REACT_RE, react, 1.0)
        mark(GENZ_RE, genz, 0.8)
        mark(LAUGH_RE, laugh, 1.6)
        mark(MONEY_RE, money, 1.0)
        mark(CONFLICT_RE, conflict, 0.8)
        mark(BORING_RE, boring, 1.0)
        for s in signals or []:
            mark(s.rx, sig[s.uid], 1.0)
        prev = ""
        for w in words:
            t = int(w["s"])
            if 0 <= t < n:
                talk[t] += 1
                if "!" in w["w"]:
                    text_heat[t] += 0.5
                if "?!" in w["w"] or "!?" in w["w"]:
                    text_heat[t] += 0.8
                if w["w"].lower().strip(".,!?") == prev and len(prev) > 1:
                    text_heat[t] += 0.7            # "no no no", "bro bro bro"
            prev = w["w"].lower().strip(".,!?")
    punct = text_heat.copy()                       # exclamations and repeats, before the kinds of moment are added
    if words:
        text_heat = _combine(punct, react, genz, laugh, money, conflict, sig, style, signals)
    loud = np.zeros(n)
    if energy and energy.get("db"):
        db = np.array(energy["db"], dtype=float)
        step = float(energy.get("step", 0.5))
        t0 = float(energy.get("t0", 0.0))
        k = max(1, int(round(1 / step)))
        m = len(db) // k
        if m:
            per_sec = db[:m * k].reshape(m, k).max(axis=1)       # loudest half second in each second
            # the speaker's own baseline: median of the surrounding two minutes
            block = 60
            nb = max(1, m // block + 1)
            meds = np.array([np.median(per_sec[i * block:(i + 1) * block]) if len(per_sec[i * block:(i + 1) * block]) else 0
                             for i in range(nb)])
            centers = np.arange(nb) * block + block / 2
            base = np.interp(np.arange(m), centers, meds)
            speaking = per_sec > (np.percentile(per_sec, 30) if m > 20 else -60)
            diff = np.where(speaking, per_sec - base, 0)
            lv = np.clip((diff - 4) / 6, 0, 2.5)                  # +4 dB over normal starts to count; +19 dB maxes out
            a = int(t0)
            loud[a:a + m] = lv[:max(0, min(m, n - a))] if a < n else 0
    heat = text_heat + 1.4 * loud * style.get("loud", 1)
    return {"n": n, "heat": heat, "text": text_heat, "loud": loud, "laugh": laugh, "money": money, "conflict": conflict,
            "react": react, "genz": genz, "boring": boring, "talk": talk, "signals": sig, "punct": punct, "has_words": bool(words)}


def _combine(punct, react, genz, laugh, money, conflict, sig, style, signals):
    text = punct + (react * style.get("react", 1) + genz * style.get("genz", 1) + laugh * style.get("laugh", 1)
                    + money * style.get("money", 1) + conflict * style.get("conflict", 1))
    for s in signals or []:
        if s.heat > 0 and s.uid in sig:
            text = text + sig[s.uid] * s.heat
    return text


def derive_timeline(base, style=None, signals=None):
    """The timeline a clip profile sees, from one built with every profile's signals (no second pass over the words).
    Same result as build_timeline(words, energy, style, signals=signals)."""
    style = style or {}
    text = _combine(base["punct"], base["react"], base["genz"], base["laugh"], base["money"], base["conflict"],
                    base["signals"], style, signals) if base.get("has_words") else base["text"]
    return {**base, "text": text, "heat": text + 1.4 * base["loud"] * style.get("loud", 1)}


def compile_brief(brief):
    """Turn the brief's want / avoid words into the patterns score_candidate looks for."""
    if brief and (brief.get("want") or brief.get("avoid")):
        brief["_wre"] = _term_re(brief["want"])
        brief["_are"] = _term_re(brief["avoid"])
    return brief


# ---------------------------------------------------------------- candidates: start at a sentence, end on a sentence

def to_sentences(words, gap=0.7, max_words=40):
    sents, cur = [], []
    for w in words:
        if cur and w["s"] - cur[-1]["e"] > gap:
            sents.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.?!]['\")\]]*$", w["w"]):
            sents.append(cur)
            cur = []
        elif len(cur) >= max_words:
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    out = []
    for i, s in enumerate(sents):
        end_w = s[-1]["w"]
        nxt = sents[i + 1][0]["s"] if i + 1 < len(sents) else s[-1]["e"] + 5
        clean = bool(re.search(r"[.?!]['\")\]]*$", end_w)) or (nxt - s[-1]["e"] > gap)
        out.append({"words": s, "s": s[0]["s"], "e": s[-1]["e"], "clean_end": clean,
                    "gap_before": s[0]["s"] - (sents[i - 1][-1]["e"] if i else 0.0)})
    return out


def widen_to_min(t0, t1, lo, words=(), t_min=0.0, t_max=None, hi=None):
    """Make [t0, t1] at least `lo` seconds long (the clip length minimum is a hard rule).
    Grows mostly after the moment (the reaction) and a little before it, then rounds out to whole sentences when that
    adds only a few seconds. Never past t_min / t_max (the start and end of the recording), nor longer than `hi`.
    -> (t0, t1), unchanged when already long enough."""
    lo = float(lo or 0)
    if lo <= 0 or t1 - t0 >= lo:
        return t0, t1
    want = lo + 0.25                                   # a little spare, so rounding never lands just under
    t_min = max(0.0, float(t_min or 0.0))
    need = want - (t1 - t0)
    a, b = t0 - need * 0.4, t1 + need * 0.6
    if a < t_min:
        b += t_min - a
        a = t_min
    if t_max is not None and b > t_max:
        a = max(t_min, a - (b - t_max))
        b = t_max
    cap = max(want, float(hi)) if hi else None
    sents = to_sentences(list(words)) if words else []
    for s in sents:                                    # don't start or end in the middle of a sentence
        if s["s"] < a < s["e"] and a - s["s"] <= 4.0 and (cap is None or b - s["s"] <= cap):
            a = max(t_min, s["s"])
        if s["s"] < b < s["e"] and s["e"] - b <= 4.0 and (cap is None or s["e"] - a <= cap) \
                and (t_max is None or s["e"] <= t_max):
            b = s["e"]
    for w in words or ():                              # never cut a word in half
        if w["s"] < a < w["e"]:
            a = max(t_min, w["s"])
        if w["s"] < b < w["e"] and (t_max is None or w["e"] <= t_max):
            b = w["e"]
    return round(a, 3), round(b, 3)


def build_candidates(words, min_len, max_len, tl=None):
    import numpy as np
    sents = to_sentences(words)
    if not sents:
        return []
    sstart = [s["s"] for s in sents]
    out, seen = [], set()

    def add(i, j, peak_t=None):
        if (i, j) in seen:
            return
        dur = sents[j]["e"] - sents[i]["s"]
        if dur < min_len or dur > max_len:
            return
        seen.add((i, j))
        ws = [w for s in sents[i:j + 1] for w in s["words"]]
        out.append({
            "start": sents[i]["s"], "end": sents[j]["e"], "dur": dur, "words": ws,
            "text": " ".join(w["w"] for w in ws), "first": " ".join(w["w"] for w in sents[i]["words"]),
            "last": " ".join(w["w"] for w in sents[j]["words"]), "gap_before": sents[i]["gap_before"],
            "clean_start": sents[i]["gap_before"] >= 0.25 or bool(i and sents[i - 1]["clean_end"]),
            "clean_end": sents[j]["clean_end"], "peak_t": peak_t, "title": "", "reason": "", "llm": None})

    import bisect
    peaks = []
    if tl is not None and tl["n"] > 5:
        h = tl["heat"]
        k = np.ones(5) / 5
        sm = np.convolve(h, k, mode="same")
        nz = sm[sm > 0]
        thr = max(1.2, float(np.percentile(nz, 90))) if len(nz) > 20 else 1.2
        order = np.argsort(-sm)
        taken = []
        limit = int(min(600, max(25, tl["n"] / 60 * 0.8)))
        for idx in order:
            if sm[idx] < thr or len(taken) >= limit:
                break
            if all(abs(idx - t) >= 12 for t in taken):
                taken.append(int(idx))
        peaks = sorted(taken)
    for tp in peaks:
        # the loudest second near this peak is the payoff
        lo, hi = max(0, tp - 3), min(tl["n"], tp + 4)
        tp = lo + int(np.argmax(tl["heat"][lo:hi]))
        ip = max(0, bisect.bisect_right(sstart, tp) - 1)
        starts = [i for i in range(max(0, ip - 14), ip + 1) if 2.0 <= tp - sents[i]["s"] <= max_len - 4 or i == ip]
        ends = [j for j in range(ip, min(len(sents), ip + 12)) if 1.0 <= sents[j]["e"] - tp <= 14 or j == ip]
        # prefer starts that are not a dangling "and/so/because…", and a few pre-roll lengths
        # start at the beat: the closest sentence starts that still make a long enough clip come first
        starts.sort(key=lambda i: (bool(WEAK_START.match(sents[i]["words"][0]["w"])), tp - sents[i]["s"]))
        ends.sort(key=lambda j: abs((sents[j]["e"] - tp) - 4))
        made = 0
        for i in starts:
            for j in ends[:5]:
                before = len(out)
                add(i, j, tp)
                made += len(out) - before
            if made >= 14:
                break
    if len(out) < 30:      # calm, talky video: fall back to plain sliding windows
        stride = max(1, len(sents) // 1500)
        for i in range(0, len(sents), stride):
            for j in range(i, len(sents)):
                if sents[j]["e"] - sents[i]["s"] > max_len:
                    break
                add(i, j)
    return out


# ---------------------------------------------------------------- scoring

WEIGHTS = {"hook": 0.28, "flow": 0.22, "value": 0.35, "trend": 0.15}


def _clamp(v):
    return int(max(0, min(100, round(v))))


def score_candidate(c, target, trend_re, tl=None, brief=None):
    text, t = c["text"], c["text"].lower()
    first, f = c["first"], c["first"].lower().strip()
    nwords = len(c["words"])
    dur = max(c["dur"], 1.0)
    reasons, flags = [], []
    a, b = int(c["start"]), int(c["end"]) + 1
    heat = tl["heat"][a:b] if tl is not None else None
    have = heat is not None and len(heat) > 0
    peak_v = float(heat.max()) if have else 0.0
    peak_t = (a + int(heat.argmax())) if have and peak_v > 0 else c.get("peak_t")
    c["peak_t"] = peak_t
    ppos = ((peak_t - c["start"]) / dur) if peak_t is not None else None

    def seg(arr, x0, x1):
        return float(tl[arr][max(0, int(x0)):max(0, int(x1)) + 1].sum()) if tl is not None else 0.0

    n_react = seg("react", a, b) if have else len(REACT_RE.findall(text))
    n_genz = seg("genz", a, b) if have else len(GENZ_RE.findall(text))
    n_laugh = seg("laugh", a, b) if have else len(LAUGH_RE.findall(text))
    n_money = seg("money", a, b) if have else len(MONEY_RE.findall(text))
    n_conf = seg("conflict", a, b) if have else len(CONFLICT_RE.findall(text))
    n_boring = seg("boring", a, b) if have else len(BORING_RE.findall(text))
    loud = tl["loud"][a:b] if have else None
    loud_max = float(loud.max()) if have else 0.0
    loud_secs = int((loud > 0.8).sum()) if have else 0

    # ---- hook: does it grab you in the first ~3 seconds?
    first_heat = float(heat[:4].sum()) if have else 0.0
    hook = 35 + min(first_heat * 9, 28)
    if f.endswith("?") or any(f.startswith(o + " ") or f == o for o in OPENERS):
        hook += 10
        reasons.append("Opens straight into the action")
    if REACT_RE.search(f) or GENZ_RE.search(f):
        hook += 8
    if MONEY_RE.search(f) or re.search(r"\d", f):
        hook += 5
    fw = len(first.split())
    if 3 <= fw <= 14:
        hook += 8
    elif fw > 26:
        hook -= 10
        flags.append("Slow opening line")
    if WEAK_START.match(f):
        hook -= 20
        flags.append("Starts mid-thought")
    elif PRONOUN_START.match(f):
        hook -= 6
    if BORING_RE.search(f):
        hook -= 25
        flags.append("Opens with intro or housekeeping")

    # ---- flow: clean cuts, payoff early, ends on the reaction
    flow = 30
    if c.get("clean_start", True):
        flow += 10
    else:
        flow -= 12
        flags.append("Starts mid-sentence")
    if c.get("clean_end", True):
        flow += 14
        reasons.append("Ends on a finished sentence")
    else:
        flow -= 18
        flags.append("Ends mid-sentence")
    if have and dur > 22 and float(heat[:int(len(heat) * 0.4)].sum()) < 0.5:
        flow -= 12
        flags.append("Slow build before anything happens")
    if ppos is not None:
        if 0.30 <= ppos <= 0.80:
            flow += 14
            reasons.append("Payoff lands partway in, then a quick finish")
        elif ppos < 0.30:
            flow += 4
        elif (brief or {}).get("_late_payoff"):
            flow += 10                     # stories and contests: the payoff at the end is the point
            reasons.append("Builds to a payoff at the end")
        else:
            flow -= 4
        after = c["end"] - peak_t
        if 1.0 <= after <= 9.0:
            flow += 10
        elif after > 14:
            flow -= 8
            flags.append("Drags on after the payoff")
    wps = nwords / dur
    if 2.2 <= wps <= 4.2:
        flow += 12
    elif wps < 1.2:
        flow -= 12
        flags.append("Lots of dead air")
    if have:
        quiet = float((tl["talk"][a:b] == 0).sum()) / max(len(tl["talk"][a:b]), 1)
        if quiet > 0.45:
            flow -= 10
            flags.append("Long silences")
    fillers = len(FILLER_RE.findall(text))
    if fillers / max(nwords, 1) > 0.05:
        flow -= 8
    if BORING_RE.search(c["last"]):
        flow -= 12
        flags.append("Ends on housekeeping talk")
    if 15 <= dur <= 50:
        flow += 6
    elif dur > 70:
        flow -= 4

    # ---- value: is there actually an entertaining moment?
    value = 18 + min(peak_v * 7, 32)
    if loud_max >= 1.2:
        value += 10
        reasons.append("Loud, high-energy moment (yelling or shouting)")
    elif loud_secs >= 3:
        value += 5
    if n_react >= 3:
        value += min(n_react, 8) * 1.8
        reasons.append("Big reactions (bro, no way, what the…)")
    if n_laugh:
        value += min(n_laugh, 3) * 5
        reasons.append("Laughter")
    if n_money:
        value += min(n_money, 3) * 4
        reasons.append("Money on the line")
    if n_conf:
        value += min(n_conf, 4) * 3
        reasons.append("Conflict or drama")
    if have and len(heat) >= 8:
        half = len(heat) // 2
        if heat[half:].sum() > heat[:half].sum() * 1.25 and heat[half:].sum() > 2:
            value += 8
            reasons.append("Builds up to the payoff")
    # short quotable lines (a punchy sentence with a reaction in it)
    quotes = [s for s in re.split(r"(?<=[.!?])\s+", text) if 2 <= len(s.split()) <= 9 and (REACT_RE.search(s) or "!" in s)]
    value += min(len(quotes), 3) * 3
    if n_boring:
        value -= min(n_boring, 3) * 9
        flags.append("Housekeeping talk")
    if have and peak_v < 1.0:
        value -= 12
        flags.append("Nothing much happens")

    # ---- trend: fits the Gen Z / streamer culture and what is being talked about now
    trend = 22
    trend += min(n_genz, 5) * 6
    if n_genz:
        reasons.append("Gen Z slang and catchphrases")
    hits = set(m.group(0).lower() for m in trend_re.finditer(text)) if trend_re else set()
    trend += min(len(hits), 3) * 7
    tb = (brief or {}).get("_trend_bonus") or 0
    if tb and hits:                         # Trend-Aware: what is trending right now counts for much more
        trend += min(len(hits), 3) * tb
        value += min(len(hits), 3) * tb / 2
    if hits:
        reasons.append("Touches trending topics: " + ", ".join(sorted(hits)[:3]))
    names = set(re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}\b", text))
    if len(names) >= 2:
        trend += 6
    trend += min(n_react, 5) * 2 + min(n_conf, 3) * 3

    # ---- what the creator asked for
    if brief and (brief.get("want") or brief.get("avoid")):
        wre, are = brief.get("_wre"), brief.get("_are")
        wh = sorted({m.group(0).lower() for m in wre.finditer(text)}) if wre else []
        ah = sorted({m.group(0).lower() for m in are.finditer(text)}) if are else []
        if wh:
            bonus = min(len(wh), 3)
            value += bonus * 10
            trend += bonus * 8
            hook += 6 if wre.search(f) else 0
            reasons.insert(0, "Matches what you asked for: " + ", ".join(wh[:3]))
        if ah:
            value -= 25
            trend -= 15
            flags.append("Contains something you said to avoid: " + ", ".join(ah[:2]))
        c["brief_hits"] = wh
    # ---- what the clip profile looks for (Gaming: clutch plays; Education: surprising facts; ...)
    sigs = (brief or {}).get("_signals")
    if sigs:
        import clip_profiles
        bonus, p_reasons, p_flags, p_hits = clip_profiles.signal_points(c, text, f, tl if have else None, sigs, a, b)
        hook, flow, value, trend = hook + bonus["hook"], flow + bonus["flow"], value + bonus["value"], trend + bonus["trend"]
        at = 1 if (brief.get("_wre") and c.get("brief_hits")) else 0
        reasons[at:at] = p_reasons[:2]
        flags = p_flags + flags
        c["profile_hits"] = p_hits
    subs = {"hook": _clamp(hook), "flow": _clamp(flow), "value": _clamp(value), "trend": _clamp(trend)}
    c["subs"] = subs
    c["reasons"] = reasons[:5]
    c["flags"] = flags[:3]
    c["total"] = _clamp(sum(subs[k] * w for k, w in ((brief or {}).get("weights") or WEIGHTS).items()))
    c["auto_title"] = make_title(c)
    return c


def make_title(c):
    s = c["first"].strip()
    s = re.sub(r"^(and|but|so|um|uh|okay|yeah)[, ]+", "", s, flags=re.I).strip()
    if len(s) > 70:
        s = s[:70].rsplit(" ", 1)[0].rstrip(",;:-") + "…"
    return (s[:1].upper() + s[1:]) if s else "Untitled clip"


def score_all(cands, target, trend_re, tl=None, brief=None):
    compile_brief(brief)
    for c in cands:
        score_candidate(c, target, trend_re, tl, brief)
    return cands


def pick(cands, n, pad=2.0, key="total"):
    """Best clips first, never overlapping each other."""
    chosen = []
    for c in sorted(cands, key=lambda c: c[key], reverse=True):
        if all(c["end"] + pad <= k["start"] or c["start"] >= k["end"] + pad for k in chosen):
            chosen.append(c)
            if len(chosen) >= n:
                break
    return chosen


def auto_count(seconds):
    """How many clips an Auto run may return: about one per 10 minutes of video, 4 to 40 (an 8 hour stream -> 40)."""
    return int(max(4, min(40, round(seconds / 600))))


def auto_select(picks, seconds):
    """Auto clip count: only the strong ones - close to the best score and clearly above average."""
    if not picks:
        return picks
    picks = sorted(picks, key=lambda c: c["total"], reverse=True)
    cap = auto_count(seconds)
    top = picks[0]["total"]
    floor = max(45, top - 30)
    keep = [c for c in picks if c["total"] >= floor][:cap]
    return keep if len(keep) >= min(3, len(picks)) else picks[:min(3, len(picks))]


# ---------------------------------------------------------------- optional LLM

def ollama_available(host):
    return localai.ollama_available(host)


def _judge(host, model, text, brief="", profile=None):
    """Ask the local AI for a second opinion, with the prompt of the clip profile in use (Viral Moments if none)."""
    import clip_profiles
    try:          # a few clips you approved and rejected, so its opinion leans towards your taste
        import trimlearn
        ex = trimlearn.examples_text()
    except Exception:
        ex = ""
    prompt = clip_profiles.ai_prompt(profile or clip_profiles.DEFAULT, text, brief)
    if ex:
        prompt = prompt.replace("Reply with JSON only:", ex.strip() + "\nReply with JSON only:", 1)
    d = localai.ask(host, model, prompt, temperature=0.2, max_tokens=300, timeout=180)
    return _apply_standard(d)


def _apply_standard(d):
    """Fold the AI's quality answers into its scores: how shareable it is counts towards value, a moment that is only
    loud can't score well on value, and no payoff costs some."""
    if not isinstance(d, dict):
        return d
    try:
        v = float(d.get("value", 50))
        if d.get("share") is not None:
            v = 0.65 * v + 0.35 * float(d["share"])
        if str(d.get("loud_only")).lower() in ("true", "1", "yes"):
            v = min(v, 40.0)
        if str(d.get("payoff")).lower() in ("false", "0", "no"):
            v -= 8
        d["value"] = max(0.0, min(100.0, v))
    except (TypeError, ValueError):
        pass
    return d


def llm_refine(cands, host, model, progress=None, brief="", profile=None, weights=None, briefs=None):
    """Blend an LLM's opinion 50/50 into each sub-score. Candidates it can't judge keep their score.
    With `briefs` ({profile: brief}), each moment is asked about with the prompt of the profile it is scored under."""
    for i, c in enumerate(cands):
        prof, w = profile, weights or WEIGHTS
        b = (briefs or {}).get(c.get("profile_key"))
        if b:
            prof, w = c["profile_key"], b.get("weights") or WEIGHTS
        try:
            d = _judge(host, model, c["text"], (b or {}).get("text") or brief, prof)
            for k in WEIGHTS:
                c["subs"][k] = _clamp(0.5 * c["subs"][k] + 0.5 * float(d.get(k, c["subs"][k])))
            c["total"] = _clamp(sum(c["subs"][k] * w[k] for k in WEIGHTS))
            c["llm"] = True
            if d.get("title"):
                c["auto_title"] = str(d["title"])[:90]
            if d.get("reason"):
                c["reasons"] = [str(d["reason"])] + c["reasons"][:3]
        except Exception:
            pass
        if progress:
            progress((i + 1) / len(cands))
    return cands
