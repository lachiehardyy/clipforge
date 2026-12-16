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
            "alright", "anyway", "honestly", "let", "lets", "let's", "god", "jesus", "christ", "seriously", "hey", "hello", "sorry", "please", "thanks", "maybe", "imagine", "bruh"}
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


# Every caption carries these (Lachie's pick: the most-used tags on TikTok and YouTube Shorts), plus one tag for the
# clip's niche and any hashtags its campaign requires (those are added in rules.apply_campaign_to_caps).
STANDARD_TAGS = ["#trending", "#trend", "#fyp", "#foryoupage", "#viral", "#shorts", "#ytshorts", "#youtubeshorts"]

# niche tag -> words in the transcript that point to it (checked in this order)
NICHES = [
    ("trading", r"\b(trad(e|es|ing|er)|stocks?|forex|crypto|bitcoin|chart|candles?|long|short(ed)?|stop ?loss|take profit|"
                r"pips?|futures|nasdaq|spy|options|calls|puts|market|entry|liquidat\w*)\b"),
    ("gaming", r"\b(game|gaming|gameplay|level|boss|respawn|ranked|clutch|kills?|hp|loot|fortnite|minecraft|valorant|"
               r"warzone|cod|fifa|gta|roblox|controller|lobby|squad|1v1|headshot)\b"),
    ("podcast", r"\b(podcast|episode|guest|mic|listeners)\b"),
    ("fitness", r"\b(gym|workout|reps?|lift(ing)?|bench|squat|protein|cardio)\b"),
    ("sports", r"\b(football|soccer|basketball|nba|nfl|ufc|boxing|goal|match|referee|fight night)\b"),
    ("music", r"\b(song|beat|rap|album|verse|studio|sing(ing)?|track)\b"),
    ("cooking", r"\b(cook(ing)?|recipe|kitchen|oven|chef)\b"),
]
NICHE_WORDS = ["trading", "gaming", "vlog", "podcast", "comedy", "reaction", "irl", "sports", "music", "fitness",
               "cooking", "tech", "finance", "crypto", "storytime", "education", "motivation", "debate", "challenge"]
_PROFILE_NICHE = {"gaming": "gaming", "podcast": "podcast", "genz_comedy": "comedy", "reactions": "reaction",
                  "debates": "debate", "storytelling": "storytime", "education": "education", "tutorial": "education",
                  "challenges": "challenge", "wholesome": "vlog"}


def niche_of_text(text, min_hits=5, min_per_1000=4.0, lead=3.0):
    """The niche a body of text is clearly about (lots of trading words, say), or None. Used on all of a creator's
    clips together, so a trader's clips are #trading even when one clip is about something else."""
    low = (text or "").lower()
    words = max(1, len(low.split()))
    counts = sorted(((len(re.findall(rx, low)), tag) for tag, rx in NICHES), reverse=True)
    (top, tag), (second, _) = counts[0], counts[1]
    if top >= min_hits and top * 1000 / words >= min_per_1000 and top >= lead * max(second, 1):
        return tag
    return None


def niche_tag(text, profile_key=None, suggested=None, creator_niche=None):
    """One hashtag for what kind of clip this is: the creator's niche when their clips are clearly about one thing
    (TJR -> #trading), else what the AI suggested (from a fixed list), else what the transcript is clearly about
    (trading, gaming…), else the clip's profile, else #vlog."""
    if creator_niche:
        return "#" + re.sub(r"[^a-z]", "", str(creator_niche).lower())
    sug = re.sub(r"[^a-z]", "", str(suggested or "").lower())
    if sug in NICHE_WORDS:
        return "#" + sug
    low = (text or "").lower()
    best, hits = None, 0
    for tag, rx in NICHES:
        n = len(re.findall(rx, low))
        if n > hits:
            best, hits = tag, n
    if best and hits >= 2:
        return "#" + best
    return "#" + _PROFILE_NICHE.get(profile_key or "", "vlog")


def hashtags(text, ents=(), profile_key=None, suggested=None, creator_niche=None):
    niche = niche_tag(text, profile_key, suggested, creator_niche)
    return [niche] + [t for t in STANDARD_TAGS if t != niche]


# ---------------------------------------------------------------- the on-screen hook
# A short line burned onto the first seconds of the clip. It sums up what the clip is about and makes people stay;
# it is never just the opening words. A bit of hype is fine; claims that aren't in the clip are not.

def _hook_from_rules(text, sents, ents, money, seed):
    """A summary-style hook from what happens in the clip (laughing, arguing, money, names, questions)."""
    import scoring
    amount = next((m for m in money if re.search(r"\d", m)), None)
    kw = keywords(text, 1)
    if amount:
        opts = [f"Bro had {amount} on the line", f"All this for {amount}?", f"{amount} on the line and chat was stressed"]
    elif scoring.LAUGH_RE.search(text):
        opts = ["Nobody could keep it together", "Chat was crying at this", "Bro lost it and so did chat"]
    elif scoring.CONFLICT_RE.search(text):
        opts = ["This got heated way too fast", "Nobody was backing down", "Chat did NOT expect it to get this heated"]
    elif ents:
        opts = [f"Wait for {ents[0]}'s reaction", f"Nobody expected {ents[0]} to say this", f"{ents[0]} was not ready for this"]
    elif scoring.REACT_RE.search(text):
        opts = ["Chat was NOT ready for this", "Nobody saw this coming", "Bro's reaction says it all"]
    elif any(x.endswith("?") and len(x.split()) >= 4 for x in sents):
        opts = ["Wait for the answer…", "Nobody expected this answer"]
    elif kw:
        opts = [f"The {kw[0]} part is actually wild", f"Wait till the {kw[0]} part", f"Bro's {kw[0]} story though…"]
    else:
        opts = ["Wait for it…", "Bro did not see this coming", "This took a turn"]
    return _pick(opts, seed)


def heuristic(text, title="", peak_t=None, start=0.0, profile_key=None, creator_niche=None):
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
    return {"main": main, "alts": [funny, curious], "tags": hashtags(text, ents, profile_key, creator_niche=creator_niche), "title": f"{_title_case(hook)} {emoji}",
            "writer": "rules"}


# ---------------------------------------------------------------- keeping the AI honest
# Small models sometimes make things up. Anything the AI writes is checked against the transcript: numbers, names and
# serious claims (died, arrested, banned…) must actually be in the clip, otherwise that line is swapped for the rules' one.

RISKY = re.compile(r"\b(died|dies|dead|death|killed|arrested|jail|prison|banned|fired|leaked|exposed|scam(med)?|sued|"
                   r"lawsuit|hacked|cheat(ed|ing)|divorce|pregnant|cancer|overdose|breaking news|confirmed|official(ly)?|"
                   r"real footage|not clickbait|robbed|robbery|stole|stolen|attacked|assaulted|shot|stabbed|crashed|hospital|"
                   r"injured|police|cops|swatted)\b", re.I)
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
    return _words_trim(s, 10)


EXAMPLES = """Example 1
Transcript: are two sides of the same coin. Come on. Stay away, bro. Dude, I busted my lip. That shit hurt. Oh God, I almost got knocked out. My chat generally got scared when you showed up on screen. They thought I was getting robbed for real. They like, oh my God, there's a monster outside. The Grinch is outside.
{"what_happens": "Someone in a Grinch costume turned up on stream, there was a scuffle, and chat thought the streamer was really being robbed.", "hook": "Chat thought bro was getting robbed 💀", "main": "Chat really thought bro was getting robbed 💀 wait till you see who it was", "funny": "The Grinch said not today 💀", "curious": "Why was chat this scared? 👀", "niche": "irl"}

Example 2
Transcript: okay so I'm long from here, stop loss is under the low. Chat is saying I'm cooked. Bro just wait. Wait. There it goes, there it goes! Up four grand, I told you, I told you chat.
{"what_happens": "Chat said the streamer's trade was doomed, then it went up four grand.", "hook": "Chat said bro was cooked… 📈", "main": "Chat said he was cooked… then this happened 📈", "funny": "\\"I told you chat\\" 😭", "curious": "Was chat right? Watch till the end 👀", "niche": "trading"}

Example 3
Transcript: one HP, one HP, no no no. He's behind me. Don't push, don't push. Oh my god! Oh my god! I'm shaking bro.
{"what_happens": "The streamer was on one HP with an enemy behind him and somehow survived.", "hook": "1 HP and chat already said GG 😭", "main": "1 HP and chat already said GG 💀 watch what bro does", "funny": "Bro's hands were shaking 😭", "curious": "How did he even survive this? 👀", "niche": "gaming"}
"""


def _prompt(text, brief, style, retry_note=""):
    return (
        "You write the on-screen hook and the post caption for short vertical clips (TikTok, YouTube Shorts, Reels) "
        "cut from livestreams.\n"
        "First read the WHOLE transcript and work out what happens, from a viewer's point of view. Then write:\n"
        '- "what_happens": one sentence summing up the whole clip.\n'
        '- "hook": the text on screen in the first seconds. 4 to 9 words. Gen Z, punchy, like a TikTok caption. '
        "It sums up the situation and holds back the payoff so people wait for it. Talk ABOUT the streamer and chat "
        '("bro", "chat"), never as the streamer ("I", "my"). Never copy a line from the transcript. End it with one '
        "emoji that fits (💀 😭 😳 👀 🔥 📈). No hashtags.\n"
        '- "main": the post caption, one short line that makes people stay to the end, with one emoji like 💀 😭 👀.\n'
        '- "funny": another caption option, a joke about the moment.\n'
        '- "curious": another caption option that builds curiosity.\n'
        f'- "niche": one word for the kind of clip: {", ".join(NICHE_WORDS)}.\n'
        "Hype and exaggeration are good. But only use names, numbers and events that are in THIS transcript. Never invent "
        "deaths, arrests, injuries, crimes, police, scandals or quotes. Nothing a platform would flag as misleading. "
        "Do not reuse the examples' words; they are only there to show the style.\n\n"
        + EXAMPLES
        + (f"\nClip type: {style}." if style else "")
        + (f"\nThe creator asked for: {brief[:300]}" if brief else "")
        + (f"\n{retry_note}" if retry_note else "")
        + "\n\nNow this clip. Reply with JSON only, same keys as the examples.\n"
        + f"Transcript: {text[:1800]}")


def _hook_problem(hook, text):
    """Why a hook can't be used, or '' if it's fine."""
    if not hook:
        return "it was empty"
    words = re.findall(r"[a-z0-9']+", hook.lower())
    if words and words[0] in ("i", "i'm", "im", "my", "me", "we", "we're", "our"):
        return "it was written as the streamer (I/my); write it about them (bro/chat)"
    if not grounded(hook, text):
        return "it mentioned names, numbers or events that are not in the transcript"
    tw = re.findall(r"[a-z0-9']+", text.lower())
    joined = " " + " ".join(tw) + " "
    if len(words) >= 4 and " " + " ".join(words) + " " in joined:
        return "it copied a line from the transcript instead of summing up the clip"
    return ""


def llm(text, title, host, model, brief="", style="", profile_key=None, creator_niche=None):
    base = heuristic(text, title, profile_key=profile_key, creator_niche=creator_niche)
    hook, d, note = "", {}, ""
    for attempt in range(2):            # one retry when the hook copies a line, talks as "I" or makes something up
        d = localai.ask(host, model, _prompt(text, brief, style, note), temperature=0.8 if attempt == 0 else 0.9,
                        max_tokens=350, timeout=localai.WRITER_TIMEOUT if model == "writer" else 90)
        hook = _clean_hook(d.get("hook") or d.get("title"))
        why = _hook_problem(hook, text)
        if not why:
            break
        note = f"Your last hook \"{hook}\" could not be used because {why}. Write a new one."
        hook = ""

    def ok(line):
        return bool(line) and grounded(line, text)

    main = _clean_line(d.get("main"), 150)
    funny = _clean_line(d.get("funny"), 150)
    curious = _clean_line(d.get("curious"), 150)
    if not hook and not ok(main):
        raise ValueError("The AI's hook and caption didn't match the clip.")
    return {"main": main if ok(main) else base["main"],
            "alts": [funny if ok(funny) else base["alts"][0], curious if ok(curious) else base["alts"][1]],
            "tags": hashtags(text, profile_key=profile_key, suggested=d.get("niche"), creator_niche=creator_niche),
            "title": _title_case(hook) if hook else base["title"], "summary": _clean_line(d.get("what_happens"), 200),
            "writer": "ai" if hook else "mixed"}


def generate(text, title="", host=None, model=None, brief="", style="", profile_key=None, creator_niche=None):
    """Hook text + captions for one clip. The local AI writes them when one is set up (the bigger "writer" model
    when it's downloaded, the smaller one if the writer is too slow or fails); otherwise the built-in writer does."""
    if host and model and (text or "").strip():
        tries = [(host, model)] + ([(host, "text")] if model == "writer" else [])
        for h, m in tries:
            try:
                return {**llm(text, title, h, m, brief, style, profile_key, creator_niche), "model": m}
            except (TimeoutError, RuntimeError, OSError):
                if m == "writer":         # too slow or crashed: the small model writes hooks for the next while
                    localai.writer_was_slow()
            except Exception:
                pass
    return heuristic(text, title, profile_key=profile_key, creator_niche=creator_niche)


def clean(c):
    """Validate what the browser sends back when someone edits a caption."""
    out = {"main": str(c.get("main", ""))[:2000], "title": str(c.get("title", ""))[:120]}
    out["alts"] = [str(a)[:2000] for a in (c.get("alts") or [])][:2]
    while len(out["alts"]) < 2:
        out["alts"].append("")
    tags = c.get("tags") or []
    if isinstance(tags, str):
        tags = tags.split()
    out["tags"] = [("#" + t.lstrip("#"))[:40] for t in (str(x).strip() for x in tags) if t.lstrip("#")][:15]
    if c.get("attribution"):
        out["attribution"] = str(c["attribution"])[:300]
    return out
