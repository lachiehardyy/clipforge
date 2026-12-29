"""Curse words and slurs are starred out in everything ClipForge shows or posts: "Ni***", "Fu**". An uncensored one can
get a YouTube or TikTok account banned.

Used for the hook, caption, title and hashtags, the words on the video (hook card and spoken-word captions), and once
more at the moment of posting, so no way of posting can skip it. In the sound, slurs are muted when a clip is rendered, and
so is heavy swearing when there is a lot of it (mute()): starring the text doesn't change what is heard.
"""
import re

# (what may stand in front and stays readable, the word that is starred). Letters swapped for signs count too.
_WORDS = [re.compile(rf"(?<![a-z])({pre})({word})(?![a-z])", re.I) for pre, word in (
    (r"[a-z]*?", r"f[u*]+c+k[a-z]*"),
    (r"(?:bull|horse|bat|ape|dip|chicken|dog)?", r"s+h+[i1!*]+t+(?:s|t?y|t?ier|t?iest|t?ing|t?ed|t?ers?|heads?|holes?|shows?|post\w*|bags?|"
                                                r"less|face[sd]?|load|storm)?"),
    (r"(?:dumb|jack|smart|bad|fat|lame|hard|punk|broke|big|kick|weird|goofy|bitch)?", r"ass(?:es|holes?|hats?)?"),
    (r"(?:son[- ]?of[- ]?a)?", r"b[i1!*]+t?a?ch(?:es|y|in|ing|ed|ass)?"),
    ("", r"n[i1!*]+[g9*]{2,}(?:[aeu3@*]\w*)?"),
    ("", r"f[a@4*][g*]{2}(?:[o0*]ts?|y|ing)?|fags?"),
    ("", r"trann(?:y|ies)|k[i1]kes?|ch[i1]nks?|sp[i1]cs?|gooks?|wetbacks?|beaners?|pakis?|dykes?|retard(?:s|ed)?"),
    ("", r"(?<!maine )coons?"),
    ("", r"dicks?|dick(?:heads?|ed|ing|rid(?:e|er|ers|ing))|puss(?:y|ies)|cunts?|cunty|cocks?|cocksuck\w*|whores?|sluts?|slutty|"
         r"bastards?|twats?|wank(?:s|ers?|ing)?|titt(?:y|ies)|tits|cum(?:s|ming|shots?)?|hoes?"))]
# said out loud: slurs about race, religion, disability, gender or sexuality are always muted; the heaviest swearing only when
# it's more than a slip (YouTube age-restricts "excessive profanity")
_SLUR = _WORDS[4:8]
_HEAVY = [_WORDS[0], re.compile(r"(?<![a-z])()(cunts?|cunty|cocksuck\w*)(?![a-z])", re.I)]
HEAVY_MAX = 2
_PAD = 0.12               # seconds muted either side of a word: speech-to-text times are a little off
_TAG = re.compile(r"(?<!\w)#\w[\w*]* ?")
STARRED = re.compile(r"[A-Za-z0-9]+\*+(?:['’][A-Za-z]+)?")        # a word that was starred out ("Ni***", "Fu**")


def _star(m):
    word = m.group(2)
    keep = 2 if len(word) > 3 else 1
    return m.group(1) + word[:keep] + "*" * (len(word) - keep)


def text(s):
    """The text with every curse word starred out. A hashtag with one in it is taken out: a starred tag finds nothing."""
    if not s or not isinstance(s, str):
        return s
    s = _TAG.sub(lambda m: "" if found(m.group(0).strip(" #")) else m.group(0), s) if "#" in s else s
    for rx in _WORDS:
        s = rx.sub(_star, s)
    return s


def found(*lines):
    """Is there a curse word in any of these that isn't starred out yet?"""
    return any(rx.sub(_star, s) != s for s in lines if s for rx in _WORDS)


def deep(x):
    """text() on every string in a caption or a list of them, whatever it's nested in."""
    if isinstance(x, str):
        return text(x)
    if isinstance(x, dict):
        return {k: deep(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [v for v in map(deep, x) if v != "" or "" in x]       # (a hashtag that went leaves no empty entry)
    return x


def words(ws):
    """Spoken words with their times, as they are shown on the video."""
    return [{**w, "w": text(w.get("w") or "")} for w in ws or []]


def cards(cs):
    return [{**c, "text": text(c.get("text") or "")} for c in cs or []]


def mute(ws):
    """Which parts of the sound are cut: [(start, end)] in the same seconds as the words' times."""
    hit = lambda rxs: [w for w in ws or [] if any(rx.search(w.get("w") or "") for rx in rxs)]
    heavy = hit(_HEAVY)
    out = []
    # a word whose time was made exact (wordtimes.py) is muted at its first time too, in case the new one is wrong
    spans = [(max(0.0, min(w["s"], w.get("s0", w["s"])) - _PAD), max(w["e"], w.get("e0", w["e"])) + _PAD)
             for w in hit(_SLUR) + (heavy if len(heavy) > HEAVY_MAX else [])]
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def mute_filter(parts, start=0.0):
    """ffmpeg audio filter that silences those parts, for sound that begins at `start`. '' when there are none."""
    on = "+".join(f"between(t,{max(0.0, a - start):.3f},{b - start:.3f})" for a, b in parts if b > start)
    return f"volume=0:enable='{on}'" if on else ""
