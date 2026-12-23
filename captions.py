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


# ---------------------------------------------------------------- who is in the clip
# Hooks with names in them hold people ("No way Kai said that to Speed 😭"). The streamer is known from the creator the
# clip came from; guests are found in the stream's title and in what is said. Fans use short names, so each streamer
# has the name hooks should call them, then every way they're written. Short names that are also ordinary words
# ("Speed", "Duke", "Case") only count when the stream title or the creator says so, never from speech alone.
# Every name here must be that person's own (checked against their channels, 2026-12-22): LosPollosTV was once listed as a
# name for Marlon, so the writer AND the check were told Marlon was on camera in all of LosPollosTV's streams.
STREAMERS = {
    "Kai Cenat": ("Kai", ["Kai Cenat", "KaiCenat", "Kai"]),
    "IShowSpeed": ("Speed", ["IShowSpeed", "iShowSpeed", "ishowspeed", "Speed", "Speedy"]),
    "Adin Ross": ("Adin", ["Adin Ross", "AdinRoss", "Adin"]),
    "xQc": ("xQc", ["xQc", "XQC", "xqcow", "xQcOW"]),
    "Duke Dennis": ("Duke", ["Duke Dennis", "DukeDennis", "Duke"]),
    "Fanum": ("Fanum", ["Fanum", "FanumTV"]),
    "Agent 00": ("Agent", ["Agent 00", "Agent00", "Agent"]),
    "ImDavisss": ("Davis", ["ImDavisss", "Davis"]),
    "Kevin Hart": ("Kevin Hart", ["Kevin Hart"]),
    "Druski": ("Druski", ["Druski"]),
    "Lacy": ("Lacy", ["Lacy"]),
    "N3on": ("N3on", ["N3on", "N3ON"]),
    "Jack Doherty": ("Jack", ["Jack Doherty", "JackDoherty", "Jack"]),
    "Sneako": ("Sneako", ["Sneako", "SNEAKO"]),
    "Jynxzi": ("Jynxzi", ["Jynxzi"]),
    "CaseOh": ("CaseOh", ["CaseOh", "caseoh_", "Caseoh", "Case"]),
    "Sketch": ("Sketch", ["Sketch", "TheSketchReal"]),
    "Plaqueboymax": ("Max", ["Plaqueboymax", "PlaqueBoyMax", "Max"]),
    "BruceDropEmOff": ("Bruce", ["BruceDropEmOff", "Bruce"]),
    "Zias": ("Zias", ["Zias"]),
    "Marlon": ("Marlon", ["Marlon"]),
    "LosPollosTV": ("LosPollosTV", ["LosPollosTV"]),
    "Rayasianboy": ("Ray", ["Rayasianboy", "Ray"]),
    "Rakai": ("Rakai", ["Rakai"]),
    "Stable Ronaldo": ("Ronaldo", ["Stable Ronaldo", "StableRonaldo"]),
    "Clix": ("Clix", ["Clix"]),
    "Tfue": ("Tfue", ["Tfue"]),
    "Bugha": ("Bugha", ["Bugha"]),
    "Ninja": ("Ninja", ["Ninja"]),
    "Tyler1": ("Tyler1", ["Tyler1", "Tyler 1", "loltyler1"]),
    "TimTheTatman": ("Tim", ["TimTheTatman", "Tim"]),
    "Dr Disrespect": ("Doc", ["Dr Disrespect", "DrDisrespect", "Doc"]),
    "Ludwig": ("Ludwig", ["Ludwig"]),
    "MrBeast": ("MrBeast", ["MrBeast", "Mr Beast"]),
    "HasanAbi": ("Hasan", ["HasanAbi", "Hasan"]),
    "Asmongold": ("Asmon", ["Asmongold", "Asmon"]),
    "Mizkif": ("Miz", ["Mizkif", "Miz"]),
    "Pokimane": ("Poki", ["Pokimane", "Poki"]),
    "Valkyrae": ("Rae", ["Valkyrae", "Rae"]),
    "Shroud": ("Shroud", ["Shroud"]),
    "Lil Yachty": ("Lil Yachty", ["Lil Yachty", "Yachty"]),
    "Chrisnxtdoor": ("Chris", ["Chrisnxtdoor", "Chris"]),
    "Silky": ("Silky", ["Silky"]),
    "Nelk": ("Nelk", ["Nelk", "NELK"]),
    "Andrew Tate": ("Tate", ["Andrew Tate", "Tate"]),
    "TJR": ("TJR", ["TJR", "TJR Trades"]),
    "Jason The Ween": ("Jason", ["jasontheween", "JasonTheWeen", "Jason The Ween", "Jason"]),
    "Joe Rogan": ("Joe Rogan", ["Joe Rogan", "Rogan", "joerogan", "PowerfulJRE", "JRE"]),
    "Theo Von": ("Theo", ["Theo Von", "TheoVon", "Theo"]),
    "Bobby Lee": ("Bobby Lee", ["Bobby Lee"]),
    "Andrew Santino": ("Santino", ["Andrew Santino", "Santino"]),
    "Bad Friends": ("Bad Friends", ["Bad Friends", "BadFriends"]),
    "Sydeon": ("Sydeon", ["Sydeon"]),
    "QuarterJade": ("QuarterJade", ["QuarterJade", "quarterjade247"]),
    "Masayoshi": ("Masayoshi", ["Masayoshi"]),
}
# What friends call them on stream, where viewers know them by another name. The hook uses the name viewers know. Only names
# they are publicly known to go by, and only when that streamer is known to be there (their stream, its title, the campaign).
# Lachie: the AI has to be certain who a name is. So no "John" for Masayoshi (any John could be meant), and anything
# doubtful ("Sydney Sweeney", "in Sydney") stays the way it was said.
SPOKEN_AS = {"Sydeon": ["Sydney"], "QuarterJade": ["Jodi"]}
# short names that are also everyday words or common first names: only from the title or the creator
_AMBIGUOUS = {"Kai", "Speed", "Speedy", "Duke", "Agent", "Davis", "Lacy", "Jack", "Case", "Sketch", "Max", "Bruce",
              "Marlon", "Ray", "Ninja", "Tim", "Doc", "Hasan", "Miz", "Rae", "Shroud", "Chris", "Silky",
              "Tate", "Clix", "Adin", "Zias", "Poki", "Jason", "Theo", "Rogan", "JRE"}
# of those, the ones plenty of other people go by: never enough to say who somebody is, not even in a title ("w/ Max")
_ANYBODY = {"Duke", "Agent", "Davis", "Jack", "Case", "Max", "Bruce", "Ray", "Tim", "Doc", "Rae", "Chris", "Jason"}
# somebody is there with the streamer: "w/ Speed", "KAI x SPEED", "ft. Druski", "vs Clix", "Lacy & Clix"
_WITH = r"(?:\bw/|\bwith\b|\bft\b\.?|\bfeat\b\.?|\bvs\b\.?|\bx\b|&|\+|,)"


# How each streamer is spoken about in public (and, for Lacy and Clix, as Lachie says). Anyone not here isn't guessed.
_HE = {"Kai Cenat", "IShowSpeed", "Adin Ross", "xQc", "Duke Dennis", "Fanum", "Agent 00", "ImDavisss", "Kevin Hart", "Druski",
       "Lacy", "Clix", "Jynxzi", "CaseOh", "Jason The Ween", "Joe Rogan", "Theo Von", "Bobby Lee", "Andrew Santino", "MrBeast",
       "Ninja", "Lil Yachty", "TJR"}
_SHE = {"Pokimane", "Valkyrae"}
_HE_WORDS = re.compile(r"\b(he|him|his|himself)\b(?!-)", re.I)
_SHE_WORDS = re.compile(r"\b(she|her|hers|herself)\b(?!-)", re.I)


def pronoun_for(name):
    return "he/him" if name in _HE else "she/her" if name in _SHE else ""


def pronoun_problem(line, text, names=""):
    """Why a line's he/she is a guess, or ''. It's fine when the people in the clip say it, or when it's how the streamer
    or guest is spoken about ("Lacy Questioned Clix Giving Her The Night": nobody said "her", and Lacy is a he)."""
    known = {pronoun_for(c) for c, (_call, al) in STREAMERS.items()
             if any(_has(a, names) for a in [c] + al) or any(_has(a, line) for a in [c] + al)}
    for rx, mine, other in ((_HE_WORDS, "he/him", "she/her"), (_SHE_WORDS, "she/her", "he/him")):
        if rx.search(line or "") and not rx.search(text or "") and mine not in known:
            return f'it guessed "{rx.search(line).group(0).lower()}" for someone; use their name, "bro" or neutral words instead'
    return ""


def _has(alias, text, cased=True):
    flags = 0 if cased else re.I
    return bool(re.search(r"(?<![A-Za-z0-9_])" + re.escape(alias) + r"(?![A-Za-z0-9_])", text or "", flags))


# what ClipForge adds to a creator's name from their page ("lacy - All Videos sorted by Date", "Kai Cenat Live")
_NAME_JUNK = re.compile(r"\s*-\s*(all\s+)?videos?\b.*$|\s+-\s*youtube$|\s+(live|clips|vods?|tv)$|^@", re.I)
# a live clip's made-up title ("lacy - All Videos sorted by Date live, 10:48: W-I-N.") says nothing about who's in it
_LIVE_TITLE = re.compile(r"\blive,\s*\d{1,2}:\d{2}\b", re.I)
# guests named in a title: "Joe Rogan Experience #2598 - Dave Smith", "Gary Owen | This Past Weekend w/ Theo Von #701",
# "KAI x SPEED", "ft. Druski"
_NAME = r"([A-Z][a-zA-Z'.]+(?:\s+[A-Z][a-zA-Z'.]+){1,2})"
_TITLE_GUEST = [re.compile(r"(?:^|\s[-–|]\s)" + _NAME + r"\s*(?:$|[|#(\[–-])"),
                re.compile(r"\b(?:ft\.?|feat\.?|w/|with)\s+" + _NAME)]


def clean_name(name):
    return _NAME_JUNK.sub("", str(name or "")).strip()


def clean_title(title):
    t = str(title or "").strip()
    return "" if _LIVE_TITLE.search(t) else t


def _in_title(alias, title):
    """True if a stream title says this person is there. A short name that is also a word needs "w/", "x", "ft"... next to
    it ("KAI x SPEED"), or a "Speed Run" would put IShowSpeed in the clip."""
    if alias in _ANYBODY:
        return False
    if alias not in _AMBIGUOUS:
        return _has(alias, title, cased=False)
    a = "(?:" + re.escape(alias) + "|" + re.escape(alias.upper()) + ")(?![A-Za-z0-9_])"
    return bool(re.search(rf"(?i:{_WITH})\s*{a}|(?<![A-Za-z0-9_]){a}\s*(?i:{_WITH})", title or ""))


# "Late Night Vibes - No Intro" is not a guest: a bare name between dashes only counts in a show's title
_SHOW = re.compile(r"#\s?\d+|\b(?:podcast|experience|episode|ep\.?\s?\d+|weekend)\b", re.I)


def title_guests(title):
    """People named in a video title who aren't in the streamer list (podcast guests): ['Dave Smith', ...]."""
    out = []
    for rx in _TITLE_GUEST if _SHOW.search(title or "") else _TITLE_GUEST[1:]:
        for m in rx.finditer(title or ""):
            nm = m.group(1).strip(" .")
            low = nm.lower()
            if nm.isupper() or any(w in low.split() for w in ("the", "experience", "podcast", "episode", "past", "weekend", "live", "day")):
                continue
            if nm not in out:
                out.append(nm)
    return out[:3]


def _canon(name, sure=False):
    """The known streamer a creator name/handle is, or None. sure: not from a name many people go by ("Max")."""
    n = re.sub(r"[^a-z0-9]", "", clean_name(name).lower())
    if not n:
        return None
    for canon, (_, aliases) in STREAMERS.items():
        if any(re.sub(r"[^a-z0-9]", "", a.lower()) == n for a in [canon] + aliases if not (sure and a in _ANYBODY)):
            return canon
    return None


def _surely(alias, text):
    """True if `alias` is said in `text` and every time it can only be the streamer: not part of a longer name ("Sydney
    Sweeney", "Aunt Jodi") and not a place ("in Sydney")."""
    said = list(re.finditer(rf"(?<!\w){re.escape(alias)}(?!\w)", text or ""))
    return bool(said) and not any(
        re.match(r"\s+(?!I\b)[A-Z]", text[m.end():]) or re.search(r"\b[A-Z][a-z]+\s+$|\b(?:in|to|from|at|near|the)\s+$", text[:m.start()])
        for m in said)


MENTIONED = "named in what is said"


def people(creator=None, source_title="", text=""):
    """Who is (likely) in the clip: [{name, call, role}] with the streamer first, then guests. `call` is the short name
    hooks should use. Guests come from the stream title, or from speech when the name can't be an ordinary word."""
    out, seen = [], set()
    source_title = clean_title(source_title)

    def add(canon, call, role, said=""):
        if canon.lower() in seen:
            return
        seen.add(canon.lower())
        out.append({"name": canon, "call": call, "role": role, "said": said,
                    "spoken": [a for a in SPOKEN_AS.get(canon, []) if _surely(a, text)]})
    cr = creator or {}
    camp = cr.get("campaign_name") or ""
    for raw in (cr.get("handle"), cr.get("name")):
        canon = _canon(raw, sure=True)
        if canon:
            add(canon, STREAMERS[canon][0], "streamer")
            break
    else:
        nm = clean_name(cr.get("name") or cr.get("handle") or "")
        if nm:
            add(nm, nm, "streamer")
    for canon, (call, aliases) in STREAMERS.items():
        names = [canon] + aliases
        in_title = any(_in_title(a, source_title) for a in names)
        in_speech = [a for a in names if a not in _AMBIGUOUS and _has(a, text)]
        if in_title:
            add(canon, call, "guest", "named in the stream title")
        elif in_speech:
            add(canon, call, "guest", MENTIONED)
        elif _has(canon, camp) and any(_has(a, source_title, cased=False) or _surely(a, text) for a in SPOKEN_AS.get(canon, [])):
            add(canon, call, "guest", "in this campaign, and named here")
    for nm in title_guests(source_title):
        canon = _canon(nm)
        if canon:
            add(canon, STREAMERS[canon][0], "guest", "named in the video title")
        elif not any(nm.lower() in (p["name"].lower(), p["call"].lower()) for p in out):
            add(nm, nm, "guest", "named in the video title")
    return out[:6]


def names_text(ppl, source_title=""):
    """Every name the hook may use beyond the transcript: the people found plus anything capitalised in the stream title."""
    bits = [clean_title(source_title)]
    for p in ppl or []:
        bits.append(p["name"])
        bits.append(p.get("call") or "")
        bits += STREAMERS.get(p["name"], ("", []))[1]
    return " ".join(b for b in bits if b)


def people_brief(ppl, source_title=""):
    """The 'who is in this' part of the AI's instructions."""
    lines = []
    source_title = clean_title(source_title)
    for p in ppl or []:
        role = "the streamer, it's their channel" if p["role"] == "streamer" else "only talked about, may not be there" \
            if p.get("said") == MENTIONED else f"guest, {p.get('said') or 'on stream'}"
        call = f'; call them "{p["call"]}"' if p.get("call") and p["call"] != p["name"] else ""
        pro = pronoun_for(p["name"])
        aka = "".join(f'; people here say "{a}", always write "{p["call"]}"' for a in p.get("spoken") or [])
        lines.append(f"- {p['name']} ({role}{call}{aka}{'; ' + pro if pro else ''})")
    out = ""
    if source_title:
        out += f"Stream title: {source_title[:160]}\n"
    if lines:
        out += "Who's in this clip:\n" + "\n".join(lines) + "\n"
        if ppl[0]["role"] == "streamer":
            out += (f"The person on camera is {ppl[0]['call']}. What happens in the clip is {ppl[0]['call']}'s, unless the words make it "
                    "certain it was somebody else.\n")
        out += ("Work out from the transcript who says or does the key thing (\"I\" is usually the streamer; replies "
                "and reactions are often the guest). When you can tell, put the names in the hook, the way fans say "
                "them: \"No way Kai said that to Speed 😭\". Only use a name when you are certain that "
                "person said it, did it or had it happen to them. With any doubt, leave the name out (\"bro\", \"they\").\n")
    return out


def use_known_names(cap, ppl):
    """A hook, caption or title that says what friends call somebody ("Sydney") gets the name viewers know ("Sydeon")."""
    def fix(t):
        for p in ppl or []:
            for a in p.get("spoken") or []:
                t = re.sub(rf"(?<!\w){re.escape(a)}(?!\w)", p["call"], t)
        return t
    if not any(p.get("spoken") for p in ppl or []):
        return cap
    cap = dict(cap)
    for k in ("main", "title", "post_title", "summary"):
        if isinstance(cap.get(k), str):
            cap[k] = fix(cap[k])
    cap["alts"] = [fix(a) if isinstance(a, str) else a for a in cap.get("alts") or []]
    if cap.get("options"):
        cap["options"] = [{**o, "text": fix(o["text"])} if isinstance(o.get("text"), str) else o for o in cap["options"]]
    return cap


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


def untitle(line, *refs):
    """Undo ClipForge's Title Case on a hook ("No Way Lacy Picked That Player" -> "No way Lacy picked that player") so
    the name check doesn't take every capitalised word for a name. A word keeps its capital only when it isn't an
    ordinary word: not in the word lists and not written in lower case in `refs` (the caption, the transcript)."""
    words = re.findall(r"[A-Za-z][A-Za-z'’]*", line or "")
    caps = [w for w in words if w[:1].isupper()]
    if len(words) < 3 or len(caps) < 0.7 * len(words):
        return line
    lower = set(re.findall(r"\b[a-z][a-z']*", " ".join(r or "" for r in refs).replace("’", "'")))
    first = [True]

    def fix(m):
        w = m.group(0)
        if first[0]:
            first[0] = False
            return w
        if w in _OK_CAPS or (len(w) > 1 and (w.isupper() or not w[1:].islower())):      # (a lone "A" is just "a")
            return w
        low = w.lower().replace("’", "'")
        base = re.sub(r"'s$", "", low)
        return w.lower() if (low in lower or base in lower or base in STOP or base in _STARTERS) else w
    return re.sub(r"[A-Za-z][A-Za-z'’]*", fix, line)


def untitle_names(line, names):
    """Undo Title Case on a line that is ALL capitalised (a post title: "Kai Told The Guest To Shave Off His Mustache"),
    keeping a capital only on the first word, ALL-CAPS words and words found capitalised in `names` (the transcript,
    the streamer, guests and stream title). The AI's raw title was already checked word for word when it was written."""
    words = re.findall(r"[A-Za-z][A-Za-z'’]*", line or "")
    caps = [w for w in words if w[:1].isupper()]
    if len(words) < 3 or len(caps) < 0.7 * len(words):
        return line
    known = {re.sub(r"'s$", "", w.replace("’", "'")).lower() for w in re.findall(r"\b[A-Z][A-Za-z'’]*", names or "")}
    first = [True]

    def fix(m):
        w = m.group(0)
        if first[0]:
            first[0] = False
            return w
        if w in _OK_CAPS or (len(w) > 1 and (w.isupper() or not w[1:].islower())):      # (a lone "A" is just "a")
            return w
        return w if re.sub(r"'s$", "", w.replace("’", "'")).lower() in known else w.lower()
    return re.sub(r"[A-Za-z][A-Za-z'’]*", fix, line)


def _norm(s):
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower())


# "stealing" in the clip is enough for "stole" in the hook: the same event in another tense, not a new claim
_FAMILIES = [re.compile(rf"\b({f})\b", re.I) for f in (
    r"steal(s|ing)?|stole|stolen|robs?|robbed|robbing|robbery|heist", r"cheat(s|ed|ing|er|ers)?", r"crash(es|ed|ing)?",
    r"scam(s|med|ming|mer|mers)?", r"leak(s|ed|ing)?", r"expos(e|es|ed|ing)", r"ban(s|ned|ning)?", r"hack(s|ed|ing|er|ers)?",
    r"attack(s|ed|ing)?", r"injur(y|ies|ed|e)", r"arrest(s|ed|ing)?", r"divorc(e|ed|ing)", r"cops?|police")]


def _same_event(word, text):
    return any(f.fullmatch(word) and f.search(text) for f in _FAMILIES)


def grounded(line, text):
    """True if `line` only states numbers, names and serious claims that are in the transcript `text`."""
    t = " " + re.sub(r"\s+", " ", _norm(text)) + " "
    digits_t = re.sub(r"[^0-9]", "", text)
    for num in re.findall(r"\d[\d,.]*", line):
        n = re.sub(r"[^0-9]", "", num)
        if n and n not in digits_t:
            return False
    for m in RISKY.finditer(line):
        if f" {_norm(m.group(0)).strip()} " not in t and not _same_event(m.group(0), text):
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


# Lachie's own caption brief (2026-12-16), used as the AI's instructions. The JSON reply format and the clip's
# transcript are added after it.
CAPTION_BRIEF = """CLIPFORGE – VIRAL CAPTION GENERATOR
You are an expert short-form content caption writer specialising in viral TikTok, YouTube Shorts and Instagram Reels.
Your job is to create short, catchy, engaging captions that make people stop scrolling and want to watch the video.

Understand the content
Analyse what is happening in the clip before writing. Look at the picture as well as the words: a face, a reaction, a costume, a fall or something in the game is often the real moment. Identify the funniest, most shocking, relatable, unexpected or interesting moment.
Do not simply describe the video. Find the most entertaining angle and turn it into a caption.

Adapt to different creators and content
- Streamers (Kai Cenat, IShowSpeed, Adin Ross, etc.): Focus on funny reactions, chaotic moments, outrageous statements, arguments, embarrassing situations and unexpected interactions.
- Podcasts: Focus on funny stories, relatable situations, controversial opinions, unexpected confessions and interesting conversations.
- Gaming: Focus on hilarious fails, rage, unbelievable moments, funny reactions and unexpected outcomes.
- IRL content: Focus on awkward interactions, funny encounters, unexpected conversations and social situations.
Adapt the language and style to the creator and the actual moment. Do not force the same caption style onto every video.

Caption rules
- Ideally 4–10 words.
- Make captions punchy, natural and conversational.
- Use Gen Z / internet language where appropriate.
- Use emojis strategically (💀😭😂🤣).
- Create curiosity without giving away the entire punchline.
- Avoid generic, boring or overly professional captions.
- Avoid repetitive sentence structures.
- Turn up what really happens: a bit of exaggeration is good. Never invent an event, a person or a fact that isn't in the clip.
- Make every caption feel like it belongs on a viral clipping account.

Output
Generate 10 different caption options for every clip.
Include a mixture of: funny captions, curiosity-driven captions, relatable captions, reaction-based captions, unexpected/shocking captions, and drama-based captions where appropriate.
Make the options genuinely different, not just slight rewordings.
Highlight your strongest 3 recommendations and identify the single best caption.
Remember: The goal is to make someone scrolling stop and watch. Write like a successful viral clipping account, not an AI social media manager."""

KINDS = ["funny", "curiosity", "relatable", "reaction", "shocking", "drama"]

EXAMPLE = """Example
Transcript: are two sides of the same coin. Come on. Stay away, bro. Dude, I busted my lip. That shit hurt. Oh God, I almost got knocked out. My chat generally got scared when you showed up on screen. They thought I was getting robbed for real. They like, oh my God, there's a monster outside. The Grinch is outside.
{"what_happens": "Someone in a Grinch costume turned up on stream, there was a scuffle, and chat thought the streamer was really being robbed.",
 "options": [{"text": "Chat thought bro was getting robbed 💀", "kind": "reaction"},
  {"text": "The Grinch said not today 😭", "kind": "funny"},
  {"text": "Why was chat this scared? 👀", "kind": "curiosity"},
  {"text": "Bro busted his lip for content 💀", "kind": "shocking"},
  {"text": "When the Grinch pulls up uninvited 😂", "kind": "relatable"},
  {"text": "Chat really called it a monster 😭", "kind": "reaction"},
  {"text": "Nobody was ready for this visitor 💀", "kind": "curiosity"},
  {"text": "The Grinch did NOT come in peace 😂", "kind": "drama"},
  {"text": "Bro almost got knocked out on stream 😭", "kind": "shocking"},
  {"text": "This is why chat panicked 👀", "kind": "curiosity"}],
 "top3": [1, 2, 3], "best": 1, "post_title": "Chat thought bro was getting robbed by the Grinch 😭", "niche": "irl"}
"""


# What makes a hook hold people (2026-12-18, Lachie: "it needs to be something that can get somebody to stay for the
# majority of the video", not "literally something somebody said").
RETENTION = """What the on-screen hook is for
The hook you mark best is burned on screen for the first seconds. Its only job is to make someone watch to the END.
- Tease the payoff (the funniest/most shocking part, usually near the end) without giving it away. Make them need to see it.
- Never just repeat something someone said. A transcript line on screen gives the moment away and holds nobody. Say what it MEANS or how people react, in your own words.
- Name the people when you know who they are. A name people recognise stops the scroll: "No way Kai said that to Speed 😭" beats "Bro said something crazy 😭".
- Who did what to whom: say who said it and who it was said to when that's the joke.
- Write it like a viewer reacting, in third person ("bro", "chat", their names), never as the streamer.
- Shapes that work (mix them up, don't reuse one): "No way X said that to Y", "X was NOT ready for what Y did", "Wait for Y's reaction to ...", "Chat thought ... ", "X instantly regretted this", "Why would X say this to Y", "This is why X doesn't trust Y anymore".
- Never use a slur, not even when someone in the clip says one.
- Be specific to THIS clip. "Wait for the reaction" or "Wait for how this goes" fits any video, so it holds nobody: say the reaction to what.
"""

# Lachie, 2026-12-22: "the ai needs to find an engaging hook, even if its slightly exaggerated to what happend the whole
# point of a visual ai is to examine whats happening then turn the visual into a engaging caption"
SEEN = """What is seen
Use what is SEEN as much as what is said. When little is said, the picture is the hook: the look on someone's face, what they do, what is behind them, what happens in the game.
- Exaggerate the reaction, never the facts. Bro stares at a price: "Bro's soul left his body at that price 💀" is good. "Bro spent his rent on this 💀" is made up.
- Never name someone because of how they look. Only use the names given to you.
- Never write a plain label like "Kai on stream" or "Streamer plays a game". There is always an angle.
"""

PICTURES = ("\n\nThe pictures are stills from this clip, in order. Look at them first: what happens, who reacts and how. Big "
            "caption text on them was added by the editor, ignore it. Fill in \"on_screen\" with one to three plain sentences "
            "on what can be seen (no names you recognise from a face).")


def seen_lines(seen):
    return (f"\n\nWhat is seen in the clip (a small AI's words for stills, in order; it can be wrong about details): {seen}"
            if seen else "")


# The post's title (2026-12-20, Lachie's standard: the titles of WClipMedia / Worthy Streamers). The on-screen hook
# teases; the title says who and what in a way that makes people tap.
TITLES = """The post title (post_title)
Also write the YouTube title for the post. It is different from the on-screen hook: it says WHO and WHAT happened, specifically, in a way that makes people tap.
- Lead with the people's names when known ("Kai", "Speed", "Theo"), then the specific thing that happened.
- 4 to 12 words, 1 or 2 emoji at the end (😂 funny, 😭 or 💀 chaotic, 😳 shocking, 🥹 or ❤️ wholesome).
- Write it in normal sentence case (capitals only for names and for one word you shout, like NOT or FAST); ClipForge puts it in Title Case.
- Curiosity without lying: never promise something the clip doesn't deliver, never invent names, numbers or events.
- Never a generic description ("Funny moment on stream", "Streamer reacts").
- Styles that work (shown as they look after Title Case): "Kai Was NOT Expecting That 😭", "Speed Actually Lost His Mind 💀", "This Conversation Got Awkward FAST 😳", "Nobody Expected Him To Say That... 😭", "Kai Tried To Set Up Speed On A Blind Date 😂", "Theo Explained Why He Never Trusts Doctors 😭".
"""

EXAMPLE_NAMES = """Second example (names known: Kai Cenat is the streamer, call them "Kai"; IShowSpeed is a guest, call them "Speed")
Transcript: Yo why you looking at me like that. Bro you smell like outside. I been outside all day bro, I just came from the gym. Nah chat he really smell like outside. That's crazy bro I'm going home. Sit down sit down I'm playing.
{"what_happens": "Kai roasted Speed live, telling him he smelled like outside, and Speed threatened to leave.",
 "options": [{"text": "No way Kai said that to Speed 😭", "kind": "reaction"},
  {"text": "Speed was NOT ready for this roast 💀", "kind": "funny"},
  {"text": "Wait for Speed's reaction to the smell check 😭", "kind": "curiosity"},
  {"text": "Kai violated Speed on stream 💀", "kind": "drama"},
  {"text": "Speed almost left over this 😭", "kind": "shocking"},
  {"text": "Everyone has that one friend 😂", "kind": "relatable"},
  {"text": "Chat couldn't believe Kai said it 💀", "kind": "reaction"},
  {"text": "Why would Kai do Speed like this 😭", "kind": "funny"},
  {"text": "Speed's face when Kai said it 💀", "kind": "curiosity"},
  {"text": "This is why Speed doesn't trust Kai 😂", "kind": "drama"}],
 "top3": [1, 3, 2], "best": 1, "post_title": "Kai told Speed he smells like outside 😭", "niche": "irl"}
"""


def _prompt(text, brief, style, retry_note="", who=""):
    return (
        CAPTION_BRIEF
        + "\n\n" + RETENTION
        + "\n" + SEEN + "\n" + TITLES
        + "\nClipForge notes: write ABOUT the creator and chat, never as them (\"I\", \"my\"). Don't copy words from the "
        "transcript. Only use names that are in this transcript or in the names below, and numbers and events that are said or seen in the clip. One emoji "
        "per caption, no hashtags. Never guess whether someone is a he or a she: use their name, \"bro\", \"chat\" or \"they\" "
        "unless the transcript or the names below say it.\n"
        f'Reply with JSON only: {{"what_happens": "...", "options": [10 x {{"text": "...", "kind": one of {"/".join(KINDS)}}}], '
        f'"top3": [three option numbers, 1 to 10], "best": one option number, "post_title": "...", '
        f'"niche": one of {", ".join(NICHE_WORDS)}}}.\n'
        "The examples only show the format and style; don't reuse their words or names.\n\n"
        + EXAMPLE + "\n" + EXAMPLE_NAMES
        + (f"\nClip type: {style}." if style else "")
        + (f"\nThe creator asked for: {brief[:300]}" if brief else "")
        + (f"\n{retry_note}" if retry_note else "")
        + "\n\nNow this clip.\n"
        + (who or "")
        + f"Transcript (the payoff is usually near the end): {text[:2400]}")


def _copied(hook, text, run=5):
    """True if the hook lifts a run of `run` words straight from the transcript (it just repeats what was said)."""
    hw = re.findall(r"[a-z0-9']+", hook.lower().replace("’", "'"))
    if len(hw) < run:
        return False
    joined = " " + " ".join(re.findall(r"[a-z0-9']+", text.lower().replace("’", "'"))) + " "
    return any(" " + " ".join(hw[k:k + run]) + " " in joined for k in range(len(hw) - run + 1))


# Slurs never go in a hook, caption or title, also when somebody in the clip says one (YouTube removes channels for it).
_SLUR = re.compile(r"(?<![a-z])(?:n[i1!*]+[g9*]{2,}(?:[aeu3@*]\w*)?|f[a@4*][g*]{2}[o0*]ts?|fags?|trann(?:y|ies)|k[i1]kes?|ch[i1]nks?|"
                   r"sp[i1]cs?|gooks?|wetbacks?|beaners?|pakis?|(?<!maine )coons?|dykes?|retard(?:s|ed)?)(?![a-z])", re.I)


def slur(*lines):
    return any(_SLUR.search(x or "") for x in lines)


def _hook_problem(hook, text, names=""):
    """Why a hook can't be used, or '' if it's fine. `names`: extra names the hook may use (stream title, guests)."""
    if not hook:
        return "it was empty"
    if slur(hook):
        return "it had a slur in it"
    words = re.findall(r"[a-z0-9']+", hook.lower())
    if words and words[0] in ("i", "i'm", "im", "my", "me", "we", "we're", "our"):
        return "it was written as the streamer (I/my); write it about them (bro/chat/their name)"
    if not grounded(hook, text + " " + (names or "")):
        return "it mentioned names, numbers or events that are not in the clip"
    if pronoun_problem(hook, text, names):
        return pronoun_problem(hook, text, names)
    tw = re.findall(r"[a-z0-9']+", text.lower())
    joined = " " + " ".join(tw) + " "
    if len(words) >= 4 and " " + " ".join(words) + " " in joined:
        return "it copied a line from the transcript instead of teasing the payoff"
    if _copied(hook, text):
        return "it repeated what someone said word for word; say what it means or how people react instead"
    return ""


def _num(v, n):
    """An option number from the model (1-based) -> 0-based index, or None."""
    try:
        i = int(str(v).strip().strip("#").split()[0]) - 1
    except (ValueError, IndexError):
        return None
    return i if 0 <= i < n else None


def _with_emoji(line, text):
    return line if _EMOJI_ANY.search(line) else f"{line} {_emotion(text)}"


_EMOJI_ANY = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B50\u2190-\u21FF]")


def _options(d, text, names=""):
    """The model's 10 options, cleaned and checked. -> list of {text, kind, ok, why, top, best} in the model's order."""
    raw = d.get("options") or d.get("captions") or []
    if isinstance(raw, dict):
        raw = list(raw.values())
    if not raw:     # a small model that ignored the list and wrote single fields
        raw = [{"text": d.get(k), "kind": kd} for k, kd in (("hook", "curiosity"), ("title", "curiosity"),
               ("main", "curiosity"), ("funny", "funny"), ("curious", "curiosity")) if d.get(k)]
        if raw and "best" not in d:
            d = {**d, "best": 1}
    opts = []
    for o in raw[:12]:
        t = o.get("text") if isinstance(o, dict) else o
        kind = str(o.get("kind") or "").lower() if isinstance(o, dict) else ""
        line = _clean_hook(t)
        if not line:
            continue
        line = _with_emoji(line, text)
        if any(o["text"].lower() == line.lower() for o in opts):
            continue
        why = _hook_problem(line, text, names)
        opts.append({"text": line, "kind": kind if kind in KINDS else "", "ok": not why, "why": why})
    n = len(opts)
    top = [i for i in (_num(v, n) for v in (d.get("top3") or [])[:3]) if i is not None]
    best = _num(d.get("best"), n)
    for i in top:
        opts[i]["top"] = True
    if best is not None:
        opts[best]["best"] = True
    return opts


def _pick_best(opts):
    """The best usable option: the model's pick, else its next top-3 pick, else the first usable one."""
    order = [i for i, o in enumerate(opts) if o.get("best")] + [i for i, o in enumerate(opts) if o.get("top")] \
        + list(range(len(opts)))
    for i in order:
        if opts[i]["ok"]:
            return i
    return None


def llm(text, title, host, model, brief="", style="", profile_key=None, creator_niche=None, who="", names="", ask=None,
        note="", seen=""):
    """The AI's 10 options, checked, best first. `ask(prompt, attempt)` -> dict overrides the local AI (Claude).
    `note`: what was wrong with an earlier hook, so the new ones avoid it. `seen`: what is seen in the clip, in words
    (a writer that looked at the pictures itself says it in its reply, as "on_screen")."""
    import seeing
    base = heuristic(text, title, profile_key=profile_key, creator_niche=creator_niche)
    opts, d, first, best = [], {}, note, None
    for attempt in range(2):            # one retry when none of the options can be used
        prompt = _prompt(text, brief, style, note, who) + seen_lines(seen)
        if ask:
            d = ask(prompt, attempt)
        else:
            d = localai.ask(host, model, prompt, temperature=0.8 if attempt == 0 else 0.9,
                            max_tokens=900, timeout=localai.WRITER_TIMEOUT + 60 if model == "writer" else 150)
        saw = str(seen or d.get("on_screen") or "").strip()[:seeing.MAX_TEXT]
        known = f"{names} {seeing.facts(saw, text + ' ' + names)}"      # a hook may use what is seen too
        opts = _options(d, text, known)
        best = _pick_best(opts)
        if best is not None:
            break
        bad = "; ".join(f"\"{o['text']}\" ({o['why']})" for o in opts[:3]) or "there were no options"
        note = (first + "\n" if first else "") + f"None of your last captions could be used: {bad}. Write 10 new ones."
    if best is None:
        raise ValueError("None of the AI's captions matched the clip.")
    # best first, then the rest of the top 3, then the others; drop ones that can't be used
    good = [o for o in opts if o["ok"]]
    good.sort(key=lambda o: (o is not opts[best], not o.get("top"), opts.index(o)))
    for o in good:
        o.pop("ok", None)
        o.pop("why", None)
    hook = good[0]["text"]
    alts = [o["text"] for o in good[1:3]]
    while len(alts) < 2:
        alts.append(base["alts"][len(alts)])
    out = {"main": hook, "alts": alts, "options": good,
           "tags": hashtags(text, profile_key=profile_key, suggested=d.get("niche"), creator_niche=creator_niche),
           "title": _title_case(hook), "summary": _clean_line(d.get("what_happens"), 200), "writer": "ai"}
    pt = post_title(d.get("post_title"), text, known)
    if saw:
        out["seen"] = saw
    if pt:
        out["post_title"] = pt
    return out


def post_title(raw, text, names=""):
    """The AI's YouTube title, cleaned and checked like a hook (no invented names, numbers or events; about the
    people, not as them; an emoji). '' when it can't be used: the post then uses the on-screen hook."""
    line = _clean_line(re.sub(r"#\S+", "", str(raw or "")), 100).strip(" \"'")
    if len(line.split()) < 3:
        return ""
    words = re.findall(r"[a-z0-9']+", line.lower())
    if words and words[0] in ("i", "i'm", "im", "my", "me", "we", "our"):
        return ""
    if slur(line) or not grounded(untitle(line, text), text + " " + (names or "")) or pronoun_problem(line, text, names):
        return ""
    out, known = _title_case(_with_emoji(line, text)), text + " " + (names or "")
    # it's read once more, in Title Case, before the clip posts (autopost.rule_problems): one that would be turned down
    # there is left out now, so it can't hold back a good clip
    return out if grounded(untitle_names(out, known), known) else ""


def _seen(look):
    return look.text() if look else ""


def _in_words(d, look):
    """Claude didn't get the pictures itself, so only the description it was given counts as seen."""
    return {**d, "on_screen": _seen(look)}


def _by_plan(prompt, look):
    """Claude on your plan writes, looking at the clip's stills itself; from the description when that doesn't work."""
    import claudeplan
    import claudewriter
    if look and claudeplan.sees() and look.jpgs():
        try:
            return claudeplan.ask(prompt + PICTURES, claudewriter._schema(), images=look.jpgs())
        except claudeplan.NoPictures as ex:
            print(f"[clipforge] {ex} It gets a description instead")
    return _in_words(claudeplan.ask(prompt + seen_lines(_seen(look)), claudewriter._schema()), look)


def generate(text, title="", host=None, model=None, brief="", style="", profile_key=None, creator_niche=None,
             creator=None, source_title="", claude_key="", note="", look=None):
    """Hook text + captions for one clip. Claude writes them when your Claude plan or an Anthropic API key is set up in
    Settings (the best writer); otherwise the local AI does (the bigger "writer" model when it's downloaded, the smaller one if the writer is
    too slow or fails); otherwise the built-in writer does. Names of the streamer and guests are given to the AI.
    look: what is seen in the clip (seeing.Look): Claude on your plan gets the stills, the others a description."""
    ppl = []
    try:
        ppl = people(creator, source_title, text)
    except Exception:
        pass
    who, names = people_brief(ppl, source_title), names_text(ppl, source_title)
    if (text or "").strip() and claude_key:
        import claudeplan
        import claudewriter
        plan = claude_key == claudeplan.PLAN            # your Claude plan (no API bill) instead of an API key
        writer = claudeplan if plan else claudewriter
        if writer.usable():
            try:
                cap = llm(text, title, None, None, brief, style, profile_key, creator_niche, who, names,
                          ask=(lambda prompt, attempt: _by_plan(prompt, look)) if plan
                          else (lambda prompt, attempt: _in_words(claudewriter.ask(claude_key, prompt + seen_lines(_seen(look))), look)),
                          note=note)
                return {**use_known_names(cap, ppl), "model": "claude", "people": [p["call"] for p in ppl]}
            except ValueError as ex:
                if not plan:
                    claudewriter.failed(ex)     # (on the plan: only this clip's hooks didn't fit, Claude itself works)
            except Exception as ex:
                writer.failed(ex)
    if host and model and (text or "").strip():
        tries = [(host, model)] + ([(host, "text")] if model == "writer" else [])
        for h, m in tries:
            try:
                cap = llm(text, title, h, m, brief, style, profile_key, creator_niche, who, names, note=note, seen=_seen(look))
                return {**use_known_names(cap, ppl), "model": m, "people": [p["call"] for p in ppl]}
            except (TimeoutError, RuntimeError, OSError):
                if m == "writer":         # too slow or crashed: the small model writes hooks for the next while
                    localai.writer_was_slow()
            except Exception:
                pass
    return heuristic(text, title, profile_key=profile_key, creator_niche=creator_niche)


# set by ClipForge, not by what you type: kept when you edit the caption in the browser
_KEEP = ("writer", "model", "hooks", "summary", "people", "read", "seen")


def clean(c, old=None):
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
    old = old or {}
    for k in _KEEP:
        if k in old:
            out[k] = old[k]
    opts = old.get("options")
    if isinstance(opts, list):              # the AI's 10 options stay, so you can switch between them
        out["options"] = opts
    if c.get("post_title"):
        out["post_title"] = str(c["post_title"])[:100]
    elif old.get("post_title") and out["title"] == str(old.get("title", ""))[:120]:
        out["post_title"] = old["post_title"]       # you changed the hook by hand: the post uses your hook as its title
    return out
