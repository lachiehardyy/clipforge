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

WEIGHTS = {"hook": 0.30, "flow": 0.25, "value": 0.25, "trend": 0.20}

HOOK_WORDS = [
    "secret", "nobody", "never", "always", "biggest", "worst", "best", "mistake", "truth",
    "crazy", "insane", "unbelievable", "shocking", "literally", "the reason", "here's why",
    "here is why", "how to", "the problem", "changed my life", "i was wrong", "you won't believe",
    "most people", "stop", "warning", "exposed", "wait", "listen", "imagine", "no way",
]
OPENERS = ("what", "why", "how", "who", "did you", "do you", "have you", "imagine", "here's",
           "here is", "listen", "the truth", "nobody", "most people", "stop", "never", "if you",
           "this is", "the biggest", "the worst", "the best", "you")
WEAK_START = re.compile(r"^(and|but|so|because|or|which|then|also|anyway|yeah|okay|um|uh)\b", re.I)
FILLER_RE = re.compile(r"\b(um+|uh+|erm|you know|i mean|kind of|sort of)\b", re.I)
VALUE_WORDS = ["how to", "step", "tip", "lesson", "learn", "because", "reason", "means", "example",
               "rule", "framework", "strategy", "mistake", "secret", "works", "why", "key",
               "the trick", "the difference", "what happens", "turns out"]
STORY_WORDS = ["when i", "one day", "i remember", "so then", "turns out", "and then", "next thing",
               "i was", "we were", "he said", "she said", "i said", "that's when", "suddenly"]
PAYOFF_WORDS = ["that's why", "which is why", "the lesson", "the point", "bottom line", "turns out",
                "so that's", "and that's", "in the end", "the answer", "that's the"]
INTENSE_WORDS = ["insane", "crazy", "wild", "shocking", "unbelievable", "nuts", "terrifying", "hilarious",
                 "disgusting", "incredible", "ridiculous", "obsessed", "furious", "heartbreaking"]
CONFLICT_WORDS = ["wrong", "overrated", "scam", "exposed", "drama", "banned", "cancelled", "fake",
                  "lied", "lie", "fired", "arrested", "sued", "versus", " vs ", "beef", "controversial",
                  "illegal", "stole", "cheated", "betrayed"]

DEFAULT_TRENDS = """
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


# ---------------------------------------------------------------- candidates

def to_sentences(words, gap=0.8):
    sents, cur = [], []
    for w in words:
        if cur and w["s"] - cur[-1]["e"] > gap:
            sents.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.?!]$", w["w"]) or len(cur) >= 45:
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    return sents


def build_candidates(words, min_len, max_len):
    sents = to_sentences(words)
    out = []
    for i in range(len(sents)):
        start = sents[i][0]["s"]
        prev_end = sents[i - 1][-1]["e"] if i else 0.0
        for j in range(i, len(sents)):
            dur = sents[j][-1]["e"] - start
            if dur > max_len:
                break
            if dur >= min_len:
                ws = [w for s in sents[i:j + 1] for w in s]
                out.append({
                    "start": start, "end": sents[j][-1]["e"], "dur": dur, "words": ws,
                    "text": " ".join(w["w"] for w in ws),
                    "first": " ".join(w["w"] for w in sents[i]),
                    "last": " ".join(w["w"] for w in sents[j]),
                    "gap_before": start - prev_end,
                    "title": "", "reason": "", "llm": None,
                })
    return out


# ---------------------------------------------------------------- scoring

def _clamp(v):
    return int(max(0, min(100, round(v))))


def score_candidate(c, target, trend_re):
    text, t = c["text"], c["text"].lower()
    first, f = c["first"], c["first"].lower().strip()
    last = c["last"].lower()
    nwords = len(c["words"])
    dur = max(c["dur"], 1.0)
    reasons = []
    flags = []

    # ---- hook
    hook = 30
    fwords = len(first.split())
    if f.endswith("?") or any(f.startswith(o + " ") or f == o for o in OPENERS):
        hook += 25
        reasons.append("Opens with a question or direct hook")
    if any(h in f for h in HOOK_WORDS):
        hook += 15
        reasons.append("Strong hook words in the first line")
    if re.search(r"\d", f):
        hook += 8
    if 4 <= fwords <= 16:
        hook += 10
    elif fwords > 28:
        hook -= 10
        flags.append("Slow opening line")
    if re.search(r"\b(you|your|you're)\b", f):
        hook += 8
    if "!" in first:
        hook += 6
    if WEAK_START.match(f):
        hook -= 20
        flags.append("Starts mid-thought")

    # ---- flow
    flow = 25
    if c["gap_before"] >= 0.4:
        flow += 8
    if re.search(r"[.?!]$", c["last"].strip()):
        flow += 15
        reasons.append("Ends on a complete thought")
    else:
        flags.append("Ends without a clean stop")
    wps = nwords / dur
    if 2.3 <= wps <= 3.6:
        flow += 22
        reasons.append("Energetic, easy-to-follow pace")
    elif 1.8 <= wps < 2.3 or 3.6 < wps <= 4.2:
        flow += 8
    else:
        flow -= 5
    gaps = sum(max(0.0, b["s"] - a["e"] - 0.35) for a, b in zip(c["words"], c["words"][1:]))
    if gaps / dur < 0.05:
        flow += 12
    elif gaps / dur > 0.15:
        flow -= 10
        flags.append("Long pauses")
    fillers = len(FILLER_RE.findall(text))
    if fillers / max(nwords, 1) * 100 <= 1:
        flow += 10
    elif fillers / max(nwords, 1) * 100 > 4:
        flow -= 10
        flags.append("Lots of filler words")
    if abs(c["dur"] - target) / target < 0.2:
        flow += 5

    # ---- value
    value = 30
    nums = len(re.findall(r"\d+", t))
    value += min(nums, 3) * 5
    vhits = sum(t.count(w) for w in VALUE_WORDS)
    value += min(vhits, 5) * 4
    if vhits >= 2:
        reasons.append("Teaches or explains something")
    shits = sum(t.count(w) for w in STORY_WORDS)
    value += min(shits, 3) * 4
    if shits >= 2:
        reasons.append("Has a story with a turn")
    if any(p in last for p in PAYOFF_WORDS):
        value += 10
        reasons.append("Lands a payoff at the end")
    uniq = len(set(re.findall(r"[a-z']+", t))) / max(nwords, 1)
    if uniq > 0.5:
        value += 8

    # ---- trend
    trend = 30
    hits = set(m.group(0).lower() for m in trend_re.finditer(text)) if trend_re else set()
    trend += min(len(hits), 4) * 12
    if hits:
        reasons.append("Touches trending topics: " + ", ".join(sorted(hits)[:3]))
    intense = sum(t.count(w) for w in INTENSE_WORDS) + min(text.count("!"), 3)
    trend += min(intense, 4) * 4
    conflict = sum(t.count(w) for w in CONFLICT_WORDS)
    trend += min(conflict, 3) * 5
    if conflict:
        reasons.append("Conflict or controversy drives comments")

    subs = {"hook": _clamp(hook), "flow": _clamp(flow), "value": _clamp(value), "trend": _clamp(trend)}
    c["subs"] = subs
    c["reasons"] = reasons[:5]
    c["flags"] = flags[:3]
    c["total"] = _clamp(sum(subs[k] * w for k, w in WEIGHTS.items()))
    c["auto_title"] = make_title(c)
    return c


def make_title(c):
    s = c["first"].strip()
    s = re.sub(r"^(and|but|so|um|uh|okay|yeah)[, ]+", "", s, flags=re.I).strip()
    if len(s) > 70:
        s = s[:70].rsplit(" ", 1)[0].rstrip(",;:-") + "…"
    return (s[:1].upper() + s[1:]) if s else "Untitled clip"


def score_all(cands, target, trend_re):
    for c in cands:
        score_candidate(c, target, trend_re)
    return cands


def pick(cands, n, pad=1.0, key="total"):
    chosen = []
    for c in sorted(cands, key=lambda c: c[key], reverse=True):
        if all(c["end"] + pad <= k["start"] or c["start"] >= k["end"] + pad for k in chosen):
            chosen.append(c)
            if len(chosen) >= n:
                break
    return chosen


# ---------------------------------------------------------------- optional LLM

def ollama_available(host):
    try:
        with urllib.request.urlopen(host + "/api/tags", timeout=2):
            return True
    except Exception:
        return False


def _judge(host, model, text):
    prompt = (
        "You are an expert short-form video editor for TikTok, Reels and Shorts. Judge this transcript "
        "excerpt as a standalone clip. Score each from 0-100: hook (does the first line grab attention), "
        "flow (clean start and end, good pacing), value (teaches, entertains or pays off), trend "
        "(topical, shareable, likely to spark comments).\n"
        'Reply with JSON only: {"hook":0,"flow":0,"value":0,"trend":0,'
        '"title":"catchy title, max 8 words","reason":"one short sentence"}\n\nTRANSCRIPT:\n' + text[:3500]
    )
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json",
                       "options": {"temperature": 0.2}}).encode()
    req = urllib.request.Request(host + "/api/generate", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(json.load(r)["response"])


def llm_refine(cands, host, model, progress=None):
    """Blend an LLM's opinion 50/50 into each sub-score. Candidates it can't judge keep their score."""
    for i, c in enumerate(cands):
        try:
            d = _judge(host, model, c["text"])
            for k in WEIGHTS:
                c["subs"][k] = _clamp(0.5 * c["subs"][k] + 0.5 * float(d.get(k, c["subs"][k])))
            c["total"] = _clamp(sum(c["subs"][k] * w for k, w in WEIGHTS.items()))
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
