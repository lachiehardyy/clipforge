"""Post captions for each clip: a main caption, two alternatives, hashtags and a short on-screen title.
Written from what is actually said in the clip. If you have a local AI (Ollama) set up in Settings it writes them;
otherwise a built-in writer does a decent first draft that you can edit before posting."""
import hashlib
import json
import re
import urllib.request

STOP = set("""a about above after again all also am an and any are aren't as at be because been before being below between both
but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each few for from further get got
had hadn't has hasn't have haven't having he he'd he'll he's her here here's hers herself him himself his how how's i i'd
i'll i'm i've if in into is isn't it it's its itself just let's like me more most mustn't my myself no nor not of off on once
only or other ought our ours ourselves out over own same shan't she she'd she'll she's should shouldn't so some such than
that that's the their theirs them themselves then there there's these they they'd they'll they're they've this those through
to too under until up very was wasn't we we'd we'll we're we've were weren't what what's when when's where where's which while
who who's whom why why's with won't would wouldn't you you'd you'll you're you've your yours yourself yourselves yeah yes okay
ok um uh gonna wanna really actually literally basically thing things going know think right want one two get go got say said
saying see look way well even still much many lot make made back come came take took need good""".split())

FUNNY = ["Nobody was ready for this one 😭", "This went from 0 to 100 real quick", "I did NOT expect that ending",
         "The way this escalated 💀", "Can't believe this actually happened", "He really said that with his whole chest"]
CURIOUS = ["Wait for the ending…", "You won't see this coming 👀", "Watch what happens next", "Stay till the end, trust me",
           "Not what I expected at all", "This is where it gets crazy"]


def _pick(options, seed):
    return options[int(hashlib.md5(seed.encode()).hexdigest(), 16) % len(options)]


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if len(s.strip()) > 3]


def _trim(s, n):
    s = re.sub(r"\s+", " ", s).strip(" .,;:-")
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0]
    return cut.rstrip(" .,;:-") + "…"


def keywords(text, n=3):
    counts = {}
    for w in re.findall(r"[A-Za-z][A-Za-z']{3,}", text):
        lw = w.lower()
        if lw in STOP or lw.endswith("ly"):
            continue
        counts[lw] = counts.get(lw, 0) + 1
    ranked = sorted(counts, key=lambda k: (-counts[k], -len(k)))
    return ranked[:n]


def hashtags(text, extra=()):
    tags = ["#" + re.sub(r"[^a-z0-9]", "", k) for k in keywords(text, 3)]
    tags = [t for t in tags if len(t) > 2]
    for e in ("#fyp", "#shorts"):
        if len(tags) < 5 and e not in tags:
            tags.append(e)
    return (list(extra) + tags)[:5]


def heuristic(text, title=""):
    sents = _sentences(text) or [text]
    seed = text[:200]
    hook = _trim(next((s for s in sents if len(s) > 15), sents[0]), 78)
    question = next((s for s in sents if s.endswith("?") and len(s) > 12), None)
    main = f"{hook} 👀" if not hook.endswith("…") else hook
    funny = _pick(FUNNY, seed)
    curious = _trim(question, 80) if question else _pick(CURIOUS, seed + "c")
    on_screen = _trim(title or hook, 46)
    return {"main": main, "alts": [funny, curious], "tags": hashtags(text), "title": on_screen}


def ollama(text, title, host, model):
    prompt = (
        "You write captions for TikTok, YouTube Shorts and Reels. Read this short clip transcript and reply with JSON only: "
        '{"main": string, "funny": string, "curious": string, "title": string, "hashtags": [3 to 5 strings]}.\n'
        "Rules: natural internet language, short, create curiosity, never reveal the punchline, no robotic wording, "
        "at most one emoji, hashtags must relate to the actual content (no generic spam). "
        '"title" is a punchy on-screen title of at most 6 words. Do not invent things that are not in the transcript.\n\n'
        f"Working title: {title}\nTranscript: {text[:1800]}")
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json"}).encode()
    req = urllib.request.Request(host + "/api/generate", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        d = json.loads(json.loads(r.read())["response"])
    tags = [("#" + re.sub(r"[^A-Za-z0-9]", "", str(t))) for t in d.get("hashtags", [])][:5]
    tags = [t for t in tags if len(t) > 2]
    return {"main": _trim(str(d["main"]), 150), "alts": [_trim(str(d["funny"]), 150), _trim(str(d["curious"]), 150)],
            "tags": tags[:5] or hashtags(text), "title": _trim(str(d["title"]), 50)}


def generate(text, title="", host=None, model=None):
    if host and model:
        try:
            return ollama(text, title, host, model)
        except Exception:
            pass
    return heuristic(text, title)


def clean(c):
    """Validate what the browser sends back when someone edits a caption."""
    out = {"main": str(c.get("main", ""))[:2000], "title": str(c.get("title", ""))[:120]}
    out["alts"] = [str(a)[:2000] for a in (c.get("alts") or [])][:2]
    while len(out["alts"]) < 2:
        out["alts"].append("")
    tags = c.get("tags") or []
    if isinstance(tags, str):
        tags = tags.split()
    out["tags"] = [("#" + t.lstrip("#"))[:40] for t in (str(x).strip() for x in tags) if t.lstrip("#")][:10]
    return out
