"""Post captions for each clip: a main caption, two alternatives, hashtags and a short on-screen title.
Written from what is actually said in the clip. If the local AI is set up in Settings (built in, or Ollama) it writes them;
otherwise a built-in writer does a decent first draft that you can edit before posting."""
import hashlib
import re

import localai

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
            "ayo", "nah", "lol", "lmao", "stop", "listen", "look", "man", "guys", "yes", "hold", "come", "oh", "bro,",
            "alright", "anyway", "honestly", "seriously", "hey", "hello", "sorry", "please", "thanks", "maybe", "imagine", "bruh"}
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


# ---------------------------------------------------------------- the on-screen hook
# A short line burned onto the first seconds of the clip. It sums up what the clip is about and makes people stay;
# it is never just the opening words. A bit of hype is fine; claims that aren't in the clip are not.

def _hook_from_rules(text, sents, ents, money, seed):
    """A summary-style hook from what happens in the clip (laughing, arguing, money, names, questions)."""
    import scoring
    amount = next((m for m in money if re.search(r"\d", m)), None)
    kw = keywords(text, 1)
    if amount:
        opts = [f"{amount} on the line", f"All this for {amount}?", f"{amount}… watch what happens"]
    elif scoring.LAUGH_RE.search(text):
        opts = ["Nobody could keep it together", "I can't stop replaying this", "This had everyone crying laughing"]
    elif scoring.CONFLICT_RE.search(text):
        opts = ["This got heated fast", "Things escalated quickly", "Nobody was backing down"]
    elif ents:
        opts = [f"Watch {ents[0]}'s reaction", f"Wait for what {ents[0]} says", f"{ents[0]} wasn't ready for this"]
    elif scoring.REACT_RE.search(text):
        opts = ["Nobody saw this coming", "Wait for the reaction", "The reaction says it all"]
    elif any(x.endswith("?") and len(x.split()) >= 4 for x in sents):
        opts = ["Wait for the answer…", "Nobody expected this answer"]
    elif kw:
        opts = [f"The {kw[0]} part is wild", f"Wait till the {kw[0]} part", f"This {kw[0]} story though…"]
    else:
        opts = ["Wait for it…", "Watch till the end", "This took a turn"]
    return _pick(opts, seed)


def heuristic(text, title="", peak_t=None, start=0.0):
    """Captions with no AI: a summary-style hook and teaser built from what happens in the clip (laughing, arguing,
    names, money), plus its punchiest line as a quote. Always about this clip; a local AI in Settings writes better ones."""
    import scoring
    sents = [LEAD_FILLER.sub("", s) for s in (_sentences(text) or [text])]
    sents = [s for s in sents if len(s) > 3] or [text]
    ents = entities(text)
    money = [m.group(0).strip() for m in scoring.MONEY_RE.finditer(text) if re.search(r"\d", m.group(0))]
    emoji = _emotion(text)
    ranked = sorted(sents, key=_heat, reverse=True)
    punch = ranked[0]
    hook = _hook_from_rules(text, sents, ents, money, text[:200] + title)
    tails = ["Wait for the end", "Watch till the end", "Don't scroll yet", "It only gets better"]
    tail = _pick(tails, title + text[-100:])
    if re.search(r"\b(wait|watch)\b", hook, re.I):
        main = f"{hook} {emoji}"
    elif hook.endswith("?"):
        main = f"{hook} {tail} {emoji}"
    else:
        main = f"{hook.rstrip('.…')}… {tail.lower()} {emoji}"
    main = main[:1].upper() + main[1:]
    funny = f"“{_trim(punch, 70)}” {_emotion(punch)}"
    q = next((s for s in sents if s.endswith("?") and len(s.split()) >= 4), None)
    if q:
        curious = f"{_trim(q, 80)} 👀"
    elif ents and money:
        curious = f"{ents[0]} and {money[0]}… watch what happens 👀"
    elif money:
        curious = f"{money[0]} on the line… watch till the end 👀"
    elif ents:
        curious = f"Wait for what {ents[0]} says here 👀"
    else:
        kw = keywords(text, 1)
        curious = f"The way the {kw[0]} thing played out 👀" if kw else "You have to see how this ends 👀"
    return {"main": main, "alts": [funny, curious], "tags": hashtags(text, ents), "title": _title_case(hook),
            "writer": "rules"}


# ---------------------------------------------------------------- keeping the AI honest
# Small models sometimes make things up. Anything the AI writes is checked against the transcript: numbers, names and
# serious claims (died, arrested, banned…) must actually be in the clip, otherwise that line is swapped for the rules' one.

RISKY = re.compile(r"\b(died|dies|dead|death|killed|arrested|jail|prison|banned|fired|leaked|exposed|scam(med)?|sued|"
                   r"lawsuit|hacked|cheat(ed|ing)|divorce|pregnant|cancer|overdose|breaking news|confirmed|official(ly)?|"
                   r"real footage|not clickbait)\b", re.I)
_OK_CAPS = {"I", "I'm", "I've", "I'd", "I'll", "OMG", "POV", "LOL", "LMAO", "WTF", "NO", "YES", "W", "L", "GG", "TV", "AI", "OK"}
# words a hook or caption often starts with; any other capitalised first word must be in the clip (it may be a name)
_STARTERS = set("""nobody no one this that these those wait watch when why how what who he she they we you i it
everyone everybody someone somebody things thing never always just not only bro chat imagine pov tell guess
the a an absolute absolutely pure total complete straight hardest biggest wildest craziest funniest best worst
dont don't didn't can't couldn't wasn't isn't won't caught moment game round final last first rage peak real
instant zero mid unreal insane crazy wild easy hard big huge main actual literally lowkey highkey hold stop""".split())
_HOOK_BANNED = re.compile(r"#|https?://|\bsubscribe\b|\blink in bio\b", re.I)


def _norm(s):
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower())


def grounded(line, text):
    """True if `line` only states numbers, names and serious claims that are in the transcript `text`."""
    t = " " + re.sub(r"\s+", " ", _norm(text)) + " "
    digits_t = re.sub(r"[^0-9]", "", text)
    for num in re.findall(r"\d[\d,.]*", line):
        n = re.sub(r"[^0-9]", "", num)
        if n and n not in digits_t:
            return False
    for m in RISKY.finditer(line):
        if f" {_norm(m.group(0)).strip()} " not in t:
            return False
    words = re.findall(r"[A-Za-z][A-Za-z'’]*", line)
    starts = {0} | {i + 1 for i, w in enumerate(re.findall(r"[A-Za-z][A-Za-z'’]*|[.!?…]", line)) if w in ".!?…"}
    k = -1
    for tok in re.findall(r"[A-Za-z][A-Za-z'’]*|[.!?…]", line):
        k += 1
        if tok in ".!?…" or tok in _OK_CAPS:
            continue
        w = tok.replace("’", "'")
        base = re.sub(r"'s$", "", w)
        low = base.lower()
        if w.isupper() and len(w) > 1:
            looks_name = len(w) <= 5 and low not in STOP and low not in _STARTERS
        elif w[:1].isupper():
            looks_name = k not in starts or (low not in STOP and low not in _STARTERS) or not w[1:].islower()
        else:
            looks_name = False
        if looks_name and f" {_norm(base).strip()} " not in t:
            return False
    return bool(words)


def _clean_line(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip().strip('"“”').strip()
    return _trim(s, n) if s else ""


def _clean_hook(s):
    s = re.sub(r"[“”\"#]", "", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip(" .,;:-")
    if not s or _HOOK_BANNED.search(s):
        return ""
    return _words_trim(s, 8)


def llm(text, title, host, model, brief="", style=""):
    prompt = (
        "You write the hook text and post captions for short vertical clips (TikTok, YouTube Shorts, Reels).\n"
        "Read the transcript of ONE clip and work out what happens in it. Then write:\n"
        '- "hook": the text shown on screen in the first seconds. 3 to 7 words. Sum up the moment so viewers HAVE to '
        "keep watching. Do not copy the opening words of the transcript. Tease the payoff, never give it away. "
        "Plain sentence case, no emoji, no hashtags.\n"
        '- "main": the post caption, one or two short sentences that make people stay to the end. You may add 1 emoji.\n'
        '- "funny": another caption option that quotes or riffs on the funniest or wildest line.\n'
        '- "curious": another caption option that builds curiosity ("wait for…", a question).\n'
        '- "hashtags": 3 to 5 hashtags about what is actually in the clip.\n'
        "Be exciting: hype, curiosity and some exaggeration are good (\"this got out of hand\", \"nobody saw this coming\"). "
        "But stay honest: only names, numbers and events that are in the transcript. Never invent deaths, arrests, "
        "bans, injuries, crimes, scandals or quotes. Nothing a platform would flag as misleading. "
        "Write like a real person online, not a robot.\n"
        + (f"Clip type: {style}.\n" if style else "")
        + (f"The creator asked for: {brief[:300]}\n" if brief else "")
        + 'Reply with JSON only: {"hook": "...", "main": "...", "funny": "...", "curious": "...", "hashtags": ["#..."]}\n\n'
        + f"Transcript: {text[:1800]}")
    d = localai.ask(host, model, prompt, temperature=0.8, max_tokens=300, timeout=90)
    base = heuristic(text, title)
    first = " ".join(re.findall(r"[a-z0-9']+", text.lower())[:5])

    def ok(line):
        return bool(line) and grounded(line, text)

    hook = _clean_hook(d.get("hook") or d.get("title"))
    if not ok(hook) or (first and " ".join(re.findall(r"[a-z0-9']+", hook.lower())[:5]) == first):
        hook = ""
    main = _clean_line(d.get("main"), 150)
    funny = _clean_line(d.get("funny"), 150)
    curious = _clean_line(d.get("curious"), 150)
    tags = [("#" + re.sub(r"[^A-Za-z0-9]", "", str(t))) for t in (d.get("hashtags") or [])]
    tags = [t for t in tags if len(t) > 2 and grounded(t[1:], text + " fyp shorts viral")][:5]
    if not hook and not ok(main):
        raise ValueError("The AI's hook and caption didn't match the clip.")
    return {"main": main if ok(main) else base["main"],
            "alts": [funny if ok(funny) else base["alts"][0], curious if ok(curious) else base["alts"][1]],
            "tags": tags or base["tags"], "title": _title_case(hook) if hook else base["title"],
            "writer": "ai" if hook else "mixed"}


def generate(text, title="", host=None, model=None, brief="", style=""):
    """Hook text + captions for one clip. The local AI writes them when one is set up; otherwise (or if its reply
    is unusable) the built-in writer does."""
    if host and model and (text or "").strip():
        try:
            return llm(text, title, host, model, brief, style)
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
