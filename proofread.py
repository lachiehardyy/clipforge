"""Reads a clip's words the way a person would, before they become captions, a hook and a title.

Two kinds of wrong word used to reach the finished clip:
  * YouTube's captions were trusted without listening. They left out "So Jamal, how do you feel about being in Japan
    right now?", so the hook said "Japan" where it should have said "Jamal", and their words came up seconds late.
  * Speech-to-text writes what it hears, not what is meant: "why would you give me the night" in a chess game.

So, for the few moments that were picked (never the whole stream, which would be slow):
  1. Where the words came from the platform's captions, the clip is listened to with the good speech model
     (orchestrator._listen_to_picks). YouTube's automatic captions are replaced by that. Captions the creator uploaded are
     kept, because they are usually careful and translate other languages, with what was heard as a second opinion.
  2. Plain rules fix what is certain: the streamer's name, "chat", a chess knight.
  3. Claude, when it is signed in, reads the lines knowing the game, the title, who is there, the names used all stream and what was said just
     before and after, and lists the words that were misheard.
A correction only counts if it sounds like what was written (or is what the second listen heard). The AI can't reword,
censor or tidy up what somebody said, and a name has to be one that is known in this stream. Times are kept.
"""
import difflib
import json
import re
import traceback

AROUND = 45.0               # seconds before and after the clip the AI reads for context
TOPIC_AROUND = 600.0        # how far around a clip to look for what is being played
MAX_FIXES = 14              # more than this for one clip isn't proofreading any more
CLOSE = 0.5                 # how alike two pieces of text must sound

SYSTEM = ("You proofread automatic transcripts of livestreams and podcasts. You only fix misheard words. "
          "Reply only with the JSON you are asked for.")
SCHEMA = {
    "type": "object",
    "properties": {"fixes": {"type": "array", "items": {
        "type": "object",
        "properties": {"clip": {"type": "integer"}, "line": {"type": "integer"}, "written": {"type": "string"},
                       "said": {"type": "string"}, "why": {"type": "string"}},
        "required": ["clip", "line", "written", "said", "why"], "additionalProperties": False}}},
    "required": ["fixes"], "additionalProperties": False}

CHESS = re.compile(r"\b(chess|checkmate|stalemate|pawns?|bishops?|rooks?|knights?|queen|castl(?:e|ed|ing)|grandmaster|"
                   r"magnus|stockfish|en passant|blunder(?:ed|s)?)\b", re.I)
_SWEAR = re.compile(r"fuck|shit|bitch|nigg|\bass\b|asshole|dick|pussy|cunt|damn|hoe\b|cock|bastard", re.I)
_COMMON = set("""i i'm i've i'd i'll the a an and but or so yo oh ok okay yeah yes no nah hey hi bro bruh dude man chat what
why how who when where wait look let let's this that these those it it's he he's she she's we we're you you're they there
here is are was were do did does don't can can't could would should not my your his her our their me him us them in on at
of to for from with if as go going come on just like now then all right alright well god jesus lord english japanese
korean chinese spanish monday tuesday wednesday thursday friday saturday sunday christmas w l lol""".split())


# ---------------------------------------------------------------- how words sound

def norm(w):
    return re.sub(r"[^a-z0-9']+", "", str(w or "").lower().replace("’", "'")).strip("'")


def sound(text):
    """A rough key for how English sounds: knight and night are the same, Lacey and Lacy are the same."""
    out = []
    for w in str(text or "").lower().replace("’", "'").split():
        w = re.sub(r"[^a-z0-9]", "", w)
        if not w:
            continue
        for a, b in ((r"^kn", "n"), (r"^gn", "n"), (r"^wr", "r"), (r"^ps", "s"), (r"^wh", "w"), (r"mb$", "m"), (r"igh", "i"),
                     (r"tch", "ch"), (r"ph", "f"), (r"gh(?=[^aeiou]|$)", ""), (r"ck", "k"), (r"c(?=[eiy])", "s"), (r"ch", "x"),
                     (r"[cq]", "k"), (r"z", "s"), (r"dg", "j"), (r"(?<=[a-z])(?:ie|ey|ee|i|y)$", "Y"), (r"(?<=[a-z])e$", "")):
            w = re.sub(a, b, w)
        w = w[:1] + re.sub(r"[aeiouhwy]", "", w[1:])
        out.append(re.sub(r"(.)\1+", r"\1", re.sub(r"^[aeiou]", "a", w)))
    return "".join(out)


def alike(a, b):
    """0 to 1: how much two bits of text sound alike."""
    x, y = "".join(norm(t) for t in str(a).split()), "".join(norm(t) for t in str(b).split())
    if not x or not y:
        return 0.0
    ka, kb = sound(a), sound(b)
    return max(difflib.SequenceMatcher(None, x, y).ratio(),
               difflib.SequenceMatcher(None, ka, kb).ratio() if min(len(ka), len(kb)) > 1 or ka == kb else 0.0)


# ---------------------------------------------------------------- the words

def strip_marks(words):
    """Notes in captions that nobody says: "[In Japanese]", ">>" for a new speaker, "[ __ ]" for a bleeped word.
    (Laughter notes stay: they help find the funny moments.)"""
    out, k = [], 0
    ws = list(words or [])
    while k < len(ws):
        t = str(ws[k].get("w") or "")
        if re.fullmatch(r">+|-+|_+|\*+", t):
            k += 1
            continue
        if t.startswith("["):
            end = next((j for j in range(k, min(k + 5, len(ws))) if "]" in str(ws[j].get("w") or "")), None)
            if end is not None:
                note = " ".join(str(w["w"]) for w in ws[k:end + 1])
                if not re.search(r"laugh|chuckl|giggl", note, re.I):
                    k = end + 1
                    continue
        t2 = re.sub(r"^>+\s*", "", t)
        if t2:
            out.append({**ws[k], "w": t2} if t2 != t else ws[k])
        k += 1
    return out


def inside(words, a, b):
    return [w for w in words or [] if a - 0.05 <= w["s"] <= b + 0.1]


def splice(words, new, a, b):
    """`words` with everything that starts in [a, b] replaced by `new`."""
    return sorted([w for w in words if w["s"] < a or w["s"] > b] + [w for w in new if a <= w["s"] <= b], key=lambda w: w["s"])


def known_names(words, least=3):
    """Names said again and again in this stream (written with a capital in the middle of a sentence). -> {lower: (Name, times)}"""
    seen, prev = {}, "."
    for w in words or []:
        t = str(w.get("w") or "")
        m = re.fullmatch(r"[\"'(]?([A-Z][a-zA-Z]{2,})(?:['’]s)?[.,!?\"')]*", t)
        if m and prev[-1:] not in ".?!-]>\"" and norm(m.group(1)) not in _COMMON:
            low = m.group(1).lower()
            nm, n = seen.get(low, (m.group(1), 0))
            seen[low] = (nm, n + 1)
        prev = t or prev
    return {k: v for k, v in seen.items() if v[1] >= least}


def is_chess(near_text, title="", game=""):
    if re.search(r"\bchess\b", f"{title} {game}", re.I):
        return True
    hits = [m.group(0).lower() for m in CHESS.finditer(near_text or "")]
    return len(hits) >= 4 and len(set(hits)) >= 2


# ---------------------------------------------------------------- making one correction

def _replace(ws, i, j, new, why):
    """ws[i:j] become the words of `new`, spread over the same time, with the punctuation and capital they had."""
    toks = str(new).split()
    old = ws[i:j]
    first, last = str(old[0]["w"]), str(old[-1]["w"])
    lead, tail = re.match(r"^[\"'(]*", first).group(0), re.search(r"[.,!?…\"')]*$", last).group(0)
    toks = [re.sub(r"^[\"(]+|[.,!?…\")]+$", "", t) for t in toks]
    toks = [t for t in toks if t]
    if not toks:
        return None
    before = str(ws[i - 1]["w"]) if i else "."
    if first.lstrip("\"'(")[:1].isupper() and (before[-1:] in ".?!" or norm(first) in _COMMON):
        toks[0] = toks[0][:1].upper() + toks[0][1:]
    toks[0], toks[-1] = lead + toks[0], toks[-1] + tail
    s, e = float(old[0]["s"]), max(float(old[-1]["e"]), float(old[0]["s"]) + 0.05)
    if len(toks) == len(old):
        out = [{**o, "w": t} for o, t in zip(old, toks)]
    else:
        step = (e - s) / len(toks)
        out = [{**old[0], "w": t, "s": round(s + k * step, 2), "e": round(s + (k + 1) * step, 2)} for k, t in enumerate(toks)]
    ws[i:j] = out
    return {"written": " ".join(str(o["w"]) for o in old), "said": " ".join(toks), "at": round(s, 2), "why": str(why or "")[:120]}


def _changed(written, said):
    """The words that differ between two versions of a phrase. -> (words before the change, old, new)"""
    a, b = written.split(), said.split()
    p = 0
    while p < min(len(a), len(b)) and norm(a[p]) == norm(b[p]):
        p += 1
    q = 0
    while q < min(len(a), len(b)) - p and norm(a[-1 - q]) == norm(b[-1 - q]):
        q += 1
    return p, a[p:len(a) - q], b[p:len(b) - q]


def allowed(old, new, names, second=""):
    """Why a correction can't be used, or ''. `names`: lower-case names known here. `second`: what the second listen heard
    around that moment."""
    o, n = " ".join(old), " ".join(new)
    if not old or not new:
        return "it adds or removes words"
    if len(old) > 5 or len(new) > 5:
        return "it rewrites too much"
    if [norm(x) for x in old] == [norm(x) for x in new]:
        return "nothing changes"
    if re.search(r"\*|\[|\]|_{2}", n):
        return "it censors or adds a note"
    heard = f" {' '.join(norm(x) for x in new)} " in f" {' '.join(norm(x) for x in second.split())} "
    if _SWEAR.search(o) and not _SWEAR.search(n) and not heard:
        return "it cleans up what was said"
    if set(re.findall(r"\d+", n)) - set(re.findall(r"\d+", o)) and not heard:
        return "it adds a number"
    if not heard and alike(o, n) < CLOSE:
        return "it doesn't sound like what was written"
    for t in new:
        bare = re.sub(r"['’]s$", "", re.sub(r"[^A-Za-z'’]", "", t))
        if bare[:1].isupper() and len(bare) > 1 and bare.lower() not in names and norm(bare) not in _COMMON and not heard \
                and norm(bare) not in {norm(x) for x in old} and sound(bare) != sound(o):
            return "that name isn't known in this stream"
    return ""


def _find(ws, toks, lo=0, hi=None):
    hi = len(ws) if hi is None else hi
    want = [norm(t) for t in toks]
    for i in range(lo, hi - len(want) + 1):
        if [norm(w["w"]) for w in ws[i:i + len(want)]] == want:
            return i
    return None


# ---------------------------------------------------------------- what is certain without an AI

def by_rules(ws, ctx):
    """Fixes that need no judgement. Changes `ws`. -> [fix]"""
    fixes = []
    calls = {}
    for p in ctx.get("people") or []:
        for nm in (p.get("call"), p.get("name")):
            if nm and " " not in nm and nm.isalpha() and len(sound(nm)) > 1:
                calls.setdefault(sound(nm), nm)
    k = 0
    while k < len(ws):
        t = str(ws[k]["w"])
        bare = re.sub(r"['’]s$", "", re.sub(r"^[\"'(]+|[.,!?…\"')]+$", "", t))
        low = bare.lower()
        new = None
        nm = calls.get(sound(bare)) if bare[:1].isupper() and len(bare) > 2 else None
        if nm and low != nm.lower() and low not in _COMMON and difflib.SequenceMatcher(None, low, nm.lower()).ratio() >= 0.75:
            new, why = nm, "how their name is spelled"
        elif low == "chad" and ctx.get("chat"):
            new, why = "chat", "talking to chat"
        elif low in ("night", "nights") and ctx.get("chess") and _is_knight(ws, k):
            new, why = "k" + low, "the chess piece"
        if new:
            if re.search(r"['’]s\W*$", t):
                new += "'s"
            f = _replace(ws, k, k + 1, new, why)
            if f:
                fixes.append(f)
        k += 1
    return fixes


def _is_knight(ws, k):
    """In a chess game, "the/my/a (free) night" is a knight, unless it's "at/all/for/through the night"."""
    prev = [norm(w["w"]) for w in ws[max(0, k - 3):k]]
    if not prev or norm(ws[k + 1]["w"] if k + 1 < len(ws) else "") in ("before", "after", "off", "out", "stream", "time"):
        return False
    det = {"the", "a", "my", "your", "his", "her", "this", "that", "their", "free", "other", "fucking", "whole"}
    if prev[-1] not in det or "whole" in prev:
        return False
    return not set(prev) & {"at", "all", "for", "through", "during", "in", "of", "last", "every", "tomorrow", "good", "end", "rest"}


def by_second_listen(ws, second, names):
    """Where the uploaded captions and the second listen disagree on one word and what was heard is a name people keep
    using in this stream, the name wins ("Japan" -> "Jamal"). Changes `ws`. -> [fix]"""
    if not second:
        return []
    a, b = [norm(w["w"]) for w in ws], [norm(w["w"]) for w in second]
    fixes = []
    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "replace" or i1 - i0 != j1 - j0 or i1 - i0 > 2:
            continue
        for i, j in zip(range(i0, i1), range(j0, j1)):
            nm = names.get(re.sub(r"'s$", "", b[j]))
            if nm and b[j] != a[i] and abs(ws[i]["s"] - second[j]["s"]) < 1.5 and alike(a[i], b[j]) >= CLOSE \
                    and a[i] not in _COMMON:
                f = _replace(ws, i, i + 1, nm[0] + ("'s" if b[j].endswith("'s") else ""), "what was heard on a second listen")
                if f:
                    fixes.append(f)
    return fixes


# ---------------------------------------------------------------- the AI

def _lines(ws, n=12):
    """The clip in short numbered lines. -> [(first word, after last word)]"""
    out, a = [], 0
    for k, w in enumerate(ws):
        size = k - a + 1
        if size >= n + 6 or (size >= 5 and str(w["w"])[-1:] in ".?!") or (size >= n and str(w["w"])[-1:] == ","):
            out.append((a, k + 1))
            a = k + 1
    if a < len(ws):
        out.append((a, len(ws)))
    return out


def _text(ws):
    return " ".join(str(w["w"]) for w in ws)


def brief(ctx):
    bits = []
    if ctx.get("title"):
        bits.append(f"Stream title: {ctx['title'][:160]}")
    if ctx.get("people"):
        bits.append("People: " + ", ".join(f"{p['name']}" + (f" (called {p['call']})" if p.get("call") and p["call"] != p["name"]
                                                              else "") + (", the streamer" if p.get("role") == "streamer" else "")
                                           for p in ctx["people"]))
    if ctx.get("names"):
        top = sorted(ctx["names"].values(), key=lambda v: -v[1])[:25]
        bits.append("Names used in this stream (times said; some may be misheard): " + ", ".join(f"{n} ({c})" for n, c in top))
    return "\n".join(bits)


def prompt(ctx, clips):
    """`clips`: [{"n", "ws", "lines", "before", "after", "second", "game"}]"""
    out = ["Automatic captions of a livestream or podcast clip are below. Speech-to-text writes words that sound right but "
           "are wrong. Read each clip, work out what it is about, and list only the words that were misheard.",
           "Look for: words that sound the same but mean something else here (in a chess game \"give me the night\" is "
           "\"give me the knight\"); names of people, games, places and brands written as another word (\"clicks "
           "said it\" when they are talking about a friend called Clix); a phrase that makes no sense but sounds like one that does "
           "(\"dead acid\" is \"deadass\").",
           "Rules: keep slang, swearing, repeated words and bad grammar exactly as they are. Never reword, censor, shorten or "
           "add words. The correction must SOUND like what is written. If you aren't sure, leave it alone. Most lines are fine: "
           "never list one that is already right. An empty list is a good answer.",
           "", brief(ctx)]
    for c in clips:
        out += ["", f"CLIP {c['n']}" + (f" (what is on: {c['game']})" if c.get("game") else "")]
        if c["before"]:
            out.append("Said just before (context only): " + c["before"][-500:])
        out.append("Lines:")
        out += [f"{k}. {_text(c['ws'][a:b])}" for k, (a, b) in enumerate(c["lines"], 1)]
        if c.get("second"):
            out.append("What a second speech-to-text heard for the whole clip (it makes mistakes too): " + _text(c["second"])[:1500])
        if c["after"]:
            out.append("Said just after (context only): " + c["after"][:400])
    out += ["", 'Reply with JSON only: {"fixes": [{"clip": 1, "line": 1, "written": "the 2 to 5 words as written, including the '
            'wrong one", "said": "the same words corrected", "why": "a few words"}]}']
    return "\n".join(out)


def apply_ai(ws, lines, got, names, second=None):
    """The AI's corrections for one clip, checked one by one. Changes `ws`. -> [fix]"""
    ws0 = [dict(w) for w in ws]
    fixes, done = [], set()
    got = [g for g in got or [] if isinstance(g, dict)][:MAX_FIXES * 2]
    for g in got:
        written, said = str(g.get("written") or ""), str(g.get("said") or "")
        p, old, new = _changed(written, said)
        try:
            a, b = lines[int(g.get("line")) - 1]
        except (TypeError, ValueError, IndexError):
            a, b = 0, len(ws0)
        at = ws0[a]["s"] if a < len(ws0) else 0
        near = _text([w for w in second or [] if at - 2 <= w["s"] <= ws0[b - 1]["e"] + 2])
        if allowed(old, new, names, near):
            continue
        key = (tuple(norm(x) for x in written.split()), tuple(norm(x) for x in said.split()))
        if key in done:
            continue
        done.add(key)
        # the same mistake is usually made every time the phrase comes up
        k, n = 0, 0
        while n < 6:
            i = _find(ws, written.split(), k)
            if i is None:
                break
            f = _replace(ws, i + p, i + p + len(old), " ".join(new), g.get("why"))
            k = i + 1
            n += 1
            if f:
                fixes.append(f)
    if len(fixes) > max(MAX_FIXES, len(ws0) // 6):      # that's a rewrite, not proofreading
        ws[:] = ws0
        return []
    return fixes


def ask_ai(ctx, clips, claude_key=""):
    """-> ({clip number: [raw fix]}, who read it). Claude reads all of a stream's clips in one go. The built-in AI isn't
    asked: tried on real clips, it made "give me the night" into "give me the check" in a chess game, with the right
    answer in its instructions."""
    def by_clip(d):
        out = {}
        for g in (d or {}).get("fixes") or []:
            if isinstance(g, dict):
                try:
                    n = int(g.get("clip"))
                except (TypeError, ValueError):
                    continue
                out.setdefault(n, []).append(g)
        return out
    if claude_key:
        import claudeplan
        import claudewriter
        plan = claude_key == claudeplan.PLAN
        w = claudeplan if plan else claudewriter
        if w.usable():
            try:
                text = prompt(ctx, clips)
                d = claudeplan.ask(text, SCHEMA, system=SYSTEM) if plan else claudewriter.ask(claude_key, text, SCHEMA)
                return by_clip(d), "claude"
            except Exception as ex:
                w.failed(ex)
                print(f"[clipforge] Claude couldn't proofread ({type(ex).__name__}); the rules did")
    return {}, "rules"


# ---------------------------------------------------------------- a stream's picked moments

def context(words, creator=None, title="", chapters=None, podcast=False):
    import captions
    low = [norm(w["w"]) for w in words or []]
    ppl = captions.people(creator, title, "")
    return {"title": captions.clean_title(title), "people": ppl, "names": known_names(words),
            "chapters": chapters or [], "chat": not podcast and low.count("chat") >= 3 and low.count("chat") >= low.count("chad") / 2
            and not any("chad" in str(p["name"]).lower() for p in ppl)}


def game_at(chapters, t):
    """The game or category Twitch lists for that moment."""
    hit = ""
    for c in chapters or []:
        if float(c.get("s") or 0) <= t:
            hit = c.get("title") or hit
    return hit


def proofread(words, spans, ctx, claude_key="", second=None):
    """`spans`: [(start, end)] of the clips. `second`: what was heard, for uploaded captions.
    -> (all the words, corrected; [[fix] per span]; who read it)"""
    names = {k: v for k, v in (ctx.get("names") or {}).items()}
    for p in ctx.get("people") or []:
        for nm in str(p["name"]).split() + str(p.get("call") or "").split():
            names.setdefault(nm.lower(), (nm, 0))
    clips, fixes = [], []
    for n, (a, b) in enumerate(spans, 1):
        ws = [dict(w) for w in strip_marks(inside(words, a, b))]
        mid = (a + b) / 2
        c = dict(ctx, chess=is_chess(_text(inside(words, a - TOPIC_AROUND, b + TOPIC_AROUND)), ctx.get("title") or "",
                                     game_at(ctx.get("chapters"), mid)))
        heard = inside(second, a, b)
        fx = by_second_listen(ws, heard, names) + by_rules(ws, c)
        fixes.append(fx)
        clips.append({"n": n, "ws": ws, "lines": _lines(ws), "second": heard, "a": a, "b": b,
                      "game": game_at(ctx.get("chapters"), mid) or ("chess" if c["chess"] else ""),
                      "before": _text(strip_marks(inside(words, a - AROUND, a - 0.2))),
                      "after": _text(strip_marks(inside(words, b + 0.2, b + AROUND)))})
    todo = [c for c in clips if c["ws"]]
    got, who = ask_ai(ctx, todo, claude_key) if todo else ({}, "rules")
    for c, fx in zip(clips, fixes):
        if got.get(c["n"]):
            fx += apply_ai(c["ws"], c["lines"], got[c["n"]], names, c["second"])
        words = splice(words, c["ws"], c["a"] - 0.05, c["b"] + 0.1)
    return words, fixes, who


def fix_text(text, fixes):
    """The same corrections in a line made from the old words (a title)."""
    for f in fixes or []:
        old, new = [re.sub(r"^[\"'(]+|[.,!?…\"')]+$", "", str(f[k])) for k in ("written", "said")]
        if old:
            text = re.sub(r"(?<!\w)" + re.escape(old) + r"(?!\w)", lambda m: new.title() if m.group(0)[:1].isupper() else new,
                          text or "", flags=re.I)
    return text


# ---------------------------------------------------------------- telling the speech model what to expect

CHESS_WORDS = ["chess", "knight", "bishop", "rook", "queen", "pawn", "checkmate"]


def hints(words, ctx, a, b):
    """Names and words the speech model should expect in [a, b]: the streamer and guests, the names used most in the
    stream, the game. (Whisper's "hotwords": with "knight" among them it hears "give me the knight".)"""
    out = [n for p in ctx.get("people") or [] for n in (p["name"], p.get("call")) if n]
    mine = {sound(x) for n in out for x in [n] + n.split()}
    top = sorted((v for v in (ctx.get("names") or {}).values() if v[1] >= 5 and sound(v[0]) not in mine), key=lambda v: -v[1])
    out += [n for n, _ in top[:8]]
    game = game_at(ctx.get("chapters"), (a + b) / 2)
    if game:
        out.append(game)
    if is_chess(_text(inside(words, a - TOPIC_AROUND, b + TOPIC_AROUND)), ctx.get("title") or "", game):
        out += CHESS_WORDS
    return ", ".join(dict.fromkeys(out)) + "." if out else ""        # the full stop matters: without it the words come back with no punctuation


def merge_heard(words, heard, a, b):
    """Captions a creator uploads spell names right, but run seconds late and leave whole lines out ("So Jamal, how do
    you feel about being in Japan right now?" was missing, so the hook was written without Jamal). So: when each word
    was said comes from what was heard, the spelling from the captions, and lines only one of them has are kept.
    -> the words of [a, b]; the captions as they are when the two hardly agree (music, a noisy crowd)"""
    ws, hs = strip_marks(inside(words, a, b)), inside(heard or [], a, b)
    m = difflib.SequenceMatcher(None, [norm(w["w"]) for w in ws], [norm(w["w"]) for w in hs], autojunk=False)
    same = sum(k.size for k in m.get_matching_blocks())
    if len(hs) < 3 or same < 0.4 * min(len(ws), len(hs)):
        return hs if not ws and len(hs) >= 3 else ws
    out, late = [], 0.0

    def place(extra, j):
        """Words only the captions have go where they were said, if there is silence enough before heard word j."""
        lo = out[-1]["e"] if out else a
        hi = hs[j]["s"] if j < len(hs) else b
        if hi - lo < 0.12 * len(extra):
            return
        for k, w in enumerate(extra):
            s = min(max(w["s"] - late, lo), hi - 0.12 * (len(extra) - k))
            lo = min(s + min(max(w["e"] - w["s"], 0.12), 0.6), hi - 0.12 * (len(extra) - k - 1))
            out.append({**w, "s": round(s, 3), "e": round(lo, 3)})

    for op, i0, i1, j0, j1 in m.get_opcodes():
        cap, got = ws[i0:i1], hs[j0:j1]
        if op == "delete":
            place(cap, j0)
        elif op == "equal" or (op == "replace" and len(cap) == len(got)
                               and all(alike(norm(x["w"]), norm(y["w"])) >= CLOSE for x, y in zip(cap, got))):
            out += [{**y, "w": x["w"]} for x, y in zip(cap, got)]
            late = cap[-1]["s"] - got[-1]["s"]
        elif op == "replace" and len(cap) > 2 * len(got) + 1:         # only bits of it were heard
            place(cap, j1)
        else:
            out += got
    return out
