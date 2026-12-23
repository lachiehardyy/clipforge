"""Curse words and slurs are starred out in everything ClipForge shows or posts: "Ni***", "Fu**". An uncensored one can
get a YouTube or TikTok account banned.

Used for the hook, caption, title and hashtags, the words on the video (hook card and spoken-word captions), and once
more at the moment of posting, so no way of posting can skip it. The sound isn't changed.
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
