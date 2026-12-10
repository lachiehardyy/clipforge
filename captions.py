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
only or other ought our ours thousand million billion hundred dollars bucks ourselves out over own same shan't she she'd she'll she's should shouldn't so some such than
that that's the their theirs them themselves then there there's these they they'd they'll they're they've this those through
to too under until up very was wasn't we we'd we'll we're we've were weren't what what's when when's where where's which while
who who's whom why why's with won't would wouldn't you you'd you'll you're you've your yours yourself yourselves yeah yes okay
ok um uh gonna wanna really actually literally basically thing things going know think right want one two get go got say said
saying see look way well even still much many lot make made back come came take took need good""".split())

LEAD_FILLER = re.compile(r"^(and|but|so|well|yeah|okay|ok|like|um+|uh+|then|anyway|alright|right)[, ]+", re.I)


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


def _words_trim(s, n):
    ws = re.sub(r"\s+", " ", s).strip(" .,;:-").split(" ")
    return " ".join(ws[:n]) + ("…" if len(ws) > n else "")


def _title_case(s):
    return " ".join(w if (w.isupper() and len(w) > 1) else w[:1].upper() + w[1:] for w in s.split(" "))


def keywords(text, n=3):
    counts = {}
    for w in re.findall(r"[A-Za-z][A-Za-z']{3,}", text):
        lw = w.lower()
        if lw in STOP or lw.endswith("ly") or lw.endswith("ing") and len(lw) < 7:
            continue
        counts[lw] = counts.get(lw, 0) + 1
    ranked = sorted(counts, key=lambda k: (-counts[k], -len(k)))
    return ranked[:n]


def entities(text, n=2):
    """Names and acronyms that are actually said in the clip (TJR, Kai, Speed, Drake…)."""
    found = {}
    skip = {"haha", "hahaha", "chat", "bro", "bruh", "yeah", "okay", "what", "this", "that", "wait", "nope", "dude", "wow", "yooo",
            "ayo", "nah", "lol", "lmao", "stop", "listen", "look", "man", "guys", "yes", "hold", "come", "oh", "bro,"}
    for m in re.finditer(r"\b([A-Z][a-z]{2,}|[A-Z]{2,6})\b", text):
        w = m.group(1)
        if w.lower() in STOP or w.lower() in skip or re.fullmatch(r"(ha)+h?", w.lower()):
            continue
        found[w] = found.get(w, 0) + 1
    return [w for w, _ in sorted(found.items(), key=lambda kv: -kv[1])][:n]


def _heat(s):
    import scoring
    h = 0.0
    for rx, w in ((scoring.REACT_RE, 1.0), (scoring.GENZ_RE, 0.8), (scoring.LAUGH_RE, 1.6), (scoring.CONFLICT_RE, 0.8), (scoring.MONEY_RE, 1.0)):
        h += w * len(rx.findall(s))
    h += 0.6 * s.count("!") + (0.5 if s.endswith("?") else 0)
    n = len(s.split())
    if n <= 10:
        h += 0.6
    if n < 3 or n > 28:
        h -= 1.0
    if scoring.BORING_RE.search(s):
        h -= 3
    return h


def _emotion(text):
    import scoring
    if scoring.MONEY_RE.search(text):
        return "💸"
    if scoring.LAUGH_RE.search(text):
        return "😂"
    if scoring.CONFLICT_RE.search(text):
        return "😤"
    if scoring.REACT_RE.search(text):
        return "😳"
    return "👀"


def hashtags(text, ents=()):
    tags = []
    for e in list(ents)[:2]:
        tags.append("#" + re.sub(r"[^a-z0-9]", "", e.lower()))
    for k in keywords(text, 3):
        t = "#" + re.sub(r"[^a-z0-9]", "", k)
        if t not in tags:
            tags.append(t)
    tags = [t for t in tags if len(t) > 2][:3]
    for e in ("#fyp", "#shorts"):
        if len(tags) < 5 and e not in tags:
            tags.append(e)
    return tags[:5]


def heuristic(text, title="", peak_t=None, start=0.0):
    """Captions made from the clip's own words: its opening line, its punchiest line, the names and numbers in it.
    (A local AI in Settings writes better ones, but these are always about this clip.)"""
    import scoring
    sents = [LEAD_FILLER.sub("", s) for s in (_sentences(text) or [text])]
    sents = [s for s in sents if len(s) > 3] or [text]
    ents = entities(text)
    money = [m.group(0).strip() for m in scoring.MONEY_RE.finditer(text) if re.search(r"\d", m.group(0))]
    emoji = _emotion(text)
    # the opening line, if it is worth reading; else the first decent sentence
    hook = next((s for s in sents[:3] if len(s.split()) >= 4 and not scoring.BORING_RE.search(s)), sents[0])
    ranked = sorted(sents, key=_heat, reverse=True)
    punch = ranked[0]
    if punch == hook and len(ranked) > 1:
        punch = ranked[1]
    hot = [s for s in ranked if _heat(s) > 0.5]
    if hot and _heat(hook) <= 0.5:          # the opening is just set-up: caption the part that actually happens
        hook = hot[0]
        punch = hot[1] if len(hot) > 1 else hot[0]
    main = _trim(hook, 78)
    if main[-1:] not in "?!…":
        main = main.rstrip(".") 
    main = f"{main} {emoji}"
    funny = f"“{_trim(punch, 70)}” {_emotion(punch)}"
    q = next((s for s in sents if s.endswith("?") and len(s.split()) >= 4), None)
    if q and q != hook:
        curious = _trim(q, 80)
    elif ents and money:
        curious = f"{ents[0]} and {money[0]}… watch what happens 👀"
    elif money:
        curious = f"{money[0]} on the line… watch till the end 👀"
    elif ents:
        curious = f"Wait for what {ents[0]} says here 👀"
    else:
        kw = keywords(text, 1)
        curious = f"The way the {kw[0]} thing played out 👀" if kw else _trim(sents[-1], 70)
    on_screen = _title_case(_words_trim(re.sub(r"[“”\"]", "", ranked[0] if _heat(ranked[0]) > 0 else hook), 7))
    return {"main": main, "alts": [funny, curious], "tags": hashtags(text, ents), "title": on_screen}


def ollama(text, title, host, model, brief=""):
    prompt = (
        "You write captions for TikTok, YouTube Shorts and Reels. Read this short clip transcript and reply with JSON only: "
        '{"main": string, "funny": string, "curious": string, "title": string, "hashtags": [3 to 5 strings]}.\n'
        "Everything must come from what is actually said in this transcript (names, numbers, the moment itself). Rules: Gen Z internet language, short, create curiosity, never reveal the punchline, no robotic wording, "
        "at most one emoji, hashtags must relate to the actual content (no generic spam). "
        '"title" is a punchy on-screen title of at most 6 words. Do not invent things that are not in the transcript.\n\n'
        + (f"The creator asked for clips like: {brief[:300]}\n" if brief else "")
        + f"Working title: {title}\nTranscript: {text[:1800]}")
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json"}).encode()
    req = urllib.request.Request(host + "/api/generate", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        d = json.loads(json.loads(r.read())["response"])
    tags = [("#" + re.sub(r"[^A-Za-z0-9]", "", str(t))) for t in d.get("hashtags", [])][:5]
    tags = [t for t in tags if len(t) > 2]
    return {"main": _trim(str(d["main"]), 150), "alts": [_trim(str(d["funny"]), 150), _trim(str(d["curious"]), 150)],
            "tags": tags[:5] or hashtags(text), "title": _trim(str(d["title"]), 50)}


def generate(text, title="", host=None, model=None, brief=""):
    if host and model:
        try:
            return ollama(text, title, host, model, brief)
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
    if c.get("attribution"):
        out["attribution"] = str(c["attribution"])[:300]
    return out
