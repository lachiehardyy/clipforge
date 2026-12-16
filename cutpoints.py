"""Where a clip starts and ends.

A clip has to start where a thought starts and end once the thought is finished: after the payoff (the answer to the
question, the reveal, the punchline) and the reaction to it. Viewers stay for that last beat, so a clip that stops
just before it, or in the middle of a sentence, is wasted.

finalize() takes a picked moment and the transcript around it and returns the final start and end:

  1. The transcript is split into lines (sentences, or stretches of speech between pauses).
  2. Each line is checked: can a clip end here (a finished sentence, not "...one of the", "What", "Urban plates,",
     and not followed straight away by the rest of the sentence)? Can a clip start here?
  3. The local AI, when there is one, reads the lines and says which line sets the moment up and which line pays it
     off. Without it (or if its answer doesn't fit) the rules decide: never before the loud beat plus a moment, and a
     question or a "watch this" at the end keeps the clip going until it is answered.
  4. The start moves back to a clean sentence start, the end forward to a clean sentence end after the payoff (and a
     quick reaction right after it).
  5. The length limits are applied in whole lines: the minimum (a hard rule) adds lines after the payoff first, then
     set-up before it; the maximum takes lines off the start before it would ever cut the payoff.
"""
import re

import scoring
from scoring import LAUGH_RE, REACT_RE

# a thought can't finish on these words: "...one of the", "...because you", "...how much is"
DANGLING = set("""
a an the and or but so because cause cuz of to for with from in into on onto at by as if than then that which who whom
whose what when where why how is are was were be been being am do does did don't doesn't didn't have has had having will
would could should can can't cannot won't gonna wanna gotta i i'm i've i'll you you're your my his her their our we
they he she it's its this these those like just um uh very really more most some any every no not about over under
after before until while since though although let's me him them us got get
""".split())
# lines that leave the viewer waiting for something: the clip goes on until it comes
SETUP_RE = re.compile(r"(?<![a-z'])(guess what|watch this|look at (this|that)|check (this|it) out|wait for it|you know what|"
                      r"how much|what (is|was|did|does|do|are|were) |what's |who (is|was|did) |where (is|was|did) |"
                      r"why (is|was|did|would) |are you ready|let'?s see|here we go|hold on|tell me)", re.I)
WEAK_START = re.compile(r"^(and|but|so|because|or|which|then|also|anyway|um|uh|like|than|to|of)\b", re.I)
PUNCT_END = re.compile(r"[.?!]['\")\]]*$")
LOWER_START = re.compile(r"^[a-z]")

LOOK_BEFORE = 15.0       # how far before the moment the set-up may start
LOOK_AFTER = 25.0        # how far after the moment the payoff may come
MAX_GROW = 20.0          # the end never moves more than this past where the moment ended


def _bare(w):
    return re.sub(r"[^a-z']", "", (w or "").lower())


def _split(words):
    """Words -> lines. A line ends at a full stop / question mark / exclamation, at a pause, or where the transcript
    starts a new capitalised sentence after a short pause (live transcripts often leave the full stops out)."""
    out, cur = [], []
    for k, w in enumerate(words):
        cur.append(w)
        nxt = words[k + 1] if k + 1 < len(words) else None
        gap = (nxt["s"] - w["e"]) if nxt else 9.0
        cap_next = bool(nxt) and _is_cap(nxt)
        if (nxt is None or PUNCT_END.search(w["w"]) or gap > 0.7 or (cap_next and gap >= 0.25)
                or (len(cur) >= 30 and gap >= 0.2) or len(cur) >= 45):
            out.append(cur)
            cur = []
    fine = []
    for ln in out:                  # a long run-on with no full stops: break it at its pauses too
        fine.extend(_break_long(ln))
    return fine


def _is_cap(w):
    return bool(re.match(r"^[A-Z]", w["w"])) and _bare(w["w"]) not in ("i", "i'm", "i'll", "i've", "i'd")


def _break_long(ws, max_len=8.0, min_gap=0.3):
    """A long run-on (no full stops) broken where a new sentence most likely starts: at a pause, else before a
    capitalised word. Lines made this way are marked "soft" so their ends can count as finished."""
    if len(ws) < 6 or ws[-1]["e"] - ws[0]["s"] <= max_len:
        return [ws]
    idx = range(2, len(ws) - 3)
    gaps = [(ws[k + 1]["s"] - ws[k]["e"], k) for k in idx]
    g, k = max(gaps) if gaps else (0.0, 0)
    if g < min_gap:
        mid = (ws[0]["s"] + ws[-1]["e"]) / 2
        caps = [k for k in idx if _is_cap(ws[k + 1]) and _bare(ws[k]["w"]) not in DANGLING]
        if not caps:
            return [ws]
        k = min(caps, key=lambda k: abs(ws[k]["e"] - mid))
    left, right = ws[:k + 1], ws[k + 1:]
    left[-1] = dict(left[-1], _soft=True)
    return _break_long(left, max_len, min_gap) + _break_long(right, max_len, min_gap)


def lines(words):
    """The transcript as lines, each marked with whether a clip can end after it and start with it."""
    words = list(words or [])
    # some transcripts come out all in lower case with no full stops: then a pause is the only sign a sentence ended
    cased = sum(1 for w in words if _is_cap(w)) >= 0.04 * max(len(words), 1)
    lower = LOWER_START if cased else re.compile(r"(?!)")
    S = []
    for k, ws in enumerate(_split(words)):
        S.append({"words": ws, "s": ws[0]["s"], "e": ws[-1]["e"], "gap_before": ws[0]["s"] - (S[-1]["e"] if S else 0.0)})
    for k, s in enumerate(S):
        last = s["words"][-1]["w"]
        nxt = S[k + 1] if k + 1 < len(S) else None
        gap = (nxt["s"] - s["e"]) if nxt else 9.0
        hanging = last.endswith((",", "-", "...", "\u2026", ":", ";")) or (_bare(last) in DANGLING and not PUNCT_END.search(last))
        if gap >= 2.0 and nxt is not None and not (lower.match(nxt["words"][0]["w"]) and gap < 8.0):
            ok = True                       # a long silence: whatever was being said, it stopped here
        elif hanging:
            ok = False
        elif nxt is not None and lower.match(nxt["words"][0]["w"]) and gap < 8.0:
            ok = False                      # the next word carries on the same sentence ("What" | "is that $7,500")
        elif PUNCT_END.search(last):
            ok = True
        else:
            ok = gap >= (0.6 if cased else 0.5) or (nxt is not None and _is_cap(nxt["words"][0]) and (gap >= 0.25 or s["words"][-1].get("_soft")))
        s["end_ok"] = ok
        s["clean_end"] = ok
        s["text"] = " ".join(w["w"] for w in s["words"])
    for k, s in enumerate(S):
        first = s["words"][0]["w"]
        prev_ok = k == 0 or S[k - 1]["end_ok"] or s["gap_before"] >= 1.0
        s["start_ok"] = bool(prev_ok and not WEAK_START.match(first) and not (lower.match(first) and s["gap_before"] < 1.0))
        s["setup"] = bool(s["text"].rstrip().endswith("?") or SETUP_RE.search(s["text"] + " "))
        s["reaction"] = len(s["words"]) <= 7 and bool(REACT_RE.search(s["text"]) or LAUGH_RE.search(s["text"]) or "!" in s["text"])
    return S


def _at(S, t):
    """Index of the line playing at time t (or the last one that started before it)."""
    k = 0
    for i, s in enumerate(S):
        if s["s"] <= t + 0.05:
            k = i
        else:
            break
    return k


def _prev_start(S, i, earliest):
    """The nearest clean line start at or before line i, no earlier than `earliest` seconds."""
    for k in range(i, -1, -1):
        if S[k]["s"] < earliest:
            break
        if S[k]["start_ok"]:
            return k
    return None


def _next_end(S, j, latest):
    """The nearest clean line end at or after line j, no later than `latest` seconds."""
    for k in range(j, len(S)):
        if S[k]["e"] > latest:
            break
        if S[k]["end_ok"]:
            return k
    return None


def _ai_pick(S, a, b, peak_t, ask):
    """Ask the local AI which line sets the moment up and which pays it off. -> (setup_idx, payoff_idx) or None."""
    lo_k, hi_k = a, b
    rows = []
    for n, k in enumerate(range(lo_k, hi_k + 1)):
        s = S[k]
        mark = " <<< loud moment" if peak_t is not None and s["s"] - 0.5 <= peak_t <= s["e"] + 0.5 else ""
        rows.append(f"{n + 1}. [{s['s'] - S[lo_k]['s']:.0f}s] {s['text'][:160]}{mark}")
    prompt = (
        "Below is part of a livestream transcript, one numbered line at a time, with the time each line starts. A short "
        "vertical clip (TikTok / Shorts) is being cut around the line marked <<< loud moment.\n"
        "Find two lines:\n"
        "- setup: the first line a viewer needs to follow the moment (where the question, story or bit starts). Don't go "
        "back further than needed.\n"
        "- payoff: the line where the moment pays off: the answer to the question, the reveal, the punchline, or the "
        "big reaction to it. It is often AFTER the loud moment. The clip will end right after this line, so never pick a "
        "line that leaves the viewer waiting for an answer.\n\n" + "\n".join(rows) +
        '\n\nReply as JSON only: {"setup": <line number>, "payoff": <line number>, "why": "<a few words>"}')
    try:
        d = ask(prompt)
        st, pay = int(d.get("setup")), int(d.get("payoff"))
    except Exception:
        return None
    n = hi_k - lo_k + 1
    if not (1 <= st <= n and 1 <= pay <= n and st <= pay):
        return None
    return lo_k + st - 1, lo_k + pay - 1, str(d.get("why") or "")[:120]


def _in_line(S, t):
    """(k, inside): the line playing at t, or the last line before t with inside=False when t falls in a pause."""
    k = _at(S, t)
    return k, S[k]["s"] < t < S[k]["e"]


def finalize(start, end, words, lo, hi, peak_t=None, t_min=0.0, t_max=None, ask=None):
    """The final [start, end] of a clip: a clean sentence start, and a clean sentence end after the payoff.
    words: the transcript ([{"w","s","e"}], source seconds) around the moment. lo / hi: the length limits (lo is a
    hard minimum). ask(prompt) -> dict: the local AI, or None for the rules alone.
    The end never moves earlier than where the moment ended (or its loud beat plus two seconds): clips only ever
    gain their payoff, they never lose one.
    -> {"start","end","setup_t","payoff_t","by","notes"}"""
    lo, hi = float(lo or 0), float(hi or 0) or 1e9
    t_min = max(0.0, float(t_min or 0.0))
    t_max = float(t_max) if t_max is not None else None
    near = [w for w in (words or []) if start - LOOK_BEFORE - 30 <= w["s"] <= end + LOOK_AFTER + 30]
    S = lines(near)
    out = {"start": start, "end": end, "setup_t": None, "payoff_t": None, "by": "rules", "notes": []}
    if not S or S[-1]["e"] < start - 1 or S[0]["s"] > end + 1:
        a, b = scoring.widen_to_min(start, end, lo, near, t_min, t_max, hi)
        out.update(start=a, end=b)
        return out
    latest = min(end + MAX_GROW, t_max if t_max is not None else 1e12)
    pk = peak_t if peak_t is not None and start - 1 <= peak_t <= end + 1 else None
    need = max(end, (pk + 2.0) if pk is not None else 0.0)     # the clip runs at least this far

    # where the end lands: inside a sentence -> on to the end of it (and of any sentence it runs into);
    # in a pause -> it may stay in the pause, after the last finished line
    k, inside = _in_line(S, need)
    if S[k]["s"] > need:              # the next line starts a hair after the end time: the line before it
        k, inside = max(0, k - 1), False
    if inside or not S[k]["end_ok"]:
        j = _next_end(S, k, latest)
        if j is None:                 # no finished sentence close after: fall back to the end as picked
            j, b_floor = k, need
        else:
            b_floor = 0.0
    else:
        j, b_floor = k, need
    # a line ending on a question or a "watch this" isn't the end yet: carry on until it's answered
    for _ in range(2):
        if not S[j]["setup"] or j + 1 >= len(S) or S[j + 1]["s"] - max(S[j]["e"], b_floor) > 4.0:
            break
        nj = _next_end(S, j + 1, latest)
        if nj is None or nj - j > 4 or S[nj]["e"] - min(start, S[j]["s"]) > hi + 0.3 or S[nj]["e"] > need + 15:
            break
        if "Kept going until the question was answered" not in out["notes"]:
            out["notes"].append("Kept going until the question was answered")
        j, b_floor = nj, 0.0

    # where the start lands: inside a sentence -> back to the start of it (or of the set-up it belongs to)
    ks, s_inside = _in_line(S, start)
    if S[ks]["s"] > start + 0.05:      # the start is in the quiet before anything is said: it stays where it is
        i, a_floor = ks, start
    elif s_inside or S[ks]["s"] >= start - 0.05:
        i = _prev_start(S, ks, start - LOOK_BEFORE)
        if i is None:
            i = ks
        a_floor = None
    else:                              # the start is in a pause: the next line starts the speech
        i = min(ks + 1, j)
        a_floor = start
    if i < ks or (s_inside and S[i]["s"] < start - 0.5):
        out["notes"].append("Starts at the beginning of the sentence")

    # the local AI's read of the set-up and the payoff: it may start earlier and end later, never cut the moment short
    if ask is not None:
        lo_k = max(0, i - 10)
        while lo_k < i and S[lo_k]["s"] < start - LOOK_BEFORE:
            lo_k += 1
        hi_k = j
        while hi_k + 1 < len(S) and S[hi_k + 1]["e"] <= min(end + LOOK_AFTER, latest) and hi_k - lo_k < 44:
            hi_k += 1
        got = _ai_pick(S, lo_k, hi_k, pk, ask)
        if got:
            s_ai, p_ai, why = got
            changed = False
            if p_ai > j:
                je = _next_end(S, p_ai, latest)
                if je is not None and S[je]["e"] - (a_floor if a_floor is not None else S[i]["s"]) <= hi + 0.3:
                    j, b_floor, changed = je, 0.0, True
                    out["notes"].append("Ends after the payoff the AI found")
            if s_ai < i:
                si = _prev_start(S, s_ai, start - LOOK_BEFORE) or s_ai
                if max(S[j]["e"], b_floor) - S[si]["s"] <= hi + 0.3:
                    i, a_floor, changed = si, None, True
                    out["notes"].append("Starts at the set-up the AI found")
            out["by"] = "ai"
            if why:
                out["notes"].append("AI: " + why)

    # a quick reaction straight after the payoff belongs in the clip
    while j + 1 < len(S) and S[j + 1]["reaction"] and S[j + 1]["end_ok"] and S[j + 1]["s"] - max(S[j]["e"], b_floor) < 1.2 \
            and S[j + 1]["e"] <= latest and S[j + 1]["e"] - S[i]["s"] <= hi + 0.3:
        j, b_floor = j + 1, 0.0
        if "Ends after the reaction" not in out["notes"]:
            out["notes"].append("Ends after the reaction")
    out["payoff_t"] = round(S[j]["s"], 2)

    A = lambda: a_floor if a_floor is not None else S[i]["s"]  # noqa: E731
    B = lambda: max(S[j]["e"], b_floor)  # noqa: E731
    # too long: lines off the start first (never past the loud beat), then the end back to an earlier clean end
    while B() - A() > hi + 0.3:
        nk = next((k for k in range(i + 1, j + 1) if S[k]["start_ok"]), None)
        if nk is not None and (pk is None or S[nk]["s"] <= pk - 1.5) and B() - S[nk]["s"] >= lo - 0.3:
            i, a_floor = nk, None
            continue
        pj = next((k for k in range(j - 1, i - 1, -1) if S[k]["end_ok"]), None)
        if pj is not None and S[pj]["e"] >= (pk + 1.0 if pk is not None else S[i]["s"]) and S[pj]["e"] - A() >= lo - 0.3:
            j, b_floor = pj, 0.0
            continue
        if nk is not None and B() - S[nk]["s"] >= lo - 0.3:
            i, a_floor = nk, None
            continue
        break
    # too short (the minimum is a hard rule): whole lines after the payoff first, then set-up before it
    turn = 0
    while B() - A() < lo - 0.3:
        grew = False
        for side in ((1, 0) if turn % 2 == 0 else (0, 1)):
            if side == 1 and j + 1 < len(S) and S[j + 1]["s"] - B() < 4.0:
                nj = _next_end(S, j + 1, latest + 10)
                if nj is not None and nj - j <= 4 and S[nj]["e"] - A() <= hi + 0.3:
                    j, b_floor, grew = nj, 0.0, True
                    break
            if side == 0 and i > 0 and A() - S[i - 1]["e"] < 4.0 and S[i - 1]["s"] >= max(t_min, start - 40):
                pi = _prev_start(S, i - 1, max(t_min, start - 40))
                if pi is not None and i - pi <= 4 and B() - S[pi]["s"] <= hi + 0.3:
                    i, a_floor, grew = pi, None, True
                    break
        turn += 1
        if not grew:
            break
    a, b = A(), B()
    if b < end - 0.05 and end - a <= hi + 0.3:      # never cut a moment short: the end only ever moves later
        b = end
    if b - a < lo - 0.3:      # not enough speech nearby: the rest is the quiet around it (whole words, never mid-sentence)
        a, b = scoring.widen_to_min(a, b, lo, near, t_min, t_max, hi)
    if b > end + 0.5:
        out["notes"].append("Ends after the payoff, on a finished sentence")
    out.update(start=round(max(t_min, a), 3), end=round(b, 3), setup_t=round(S[i]["s"], 2))
    return out


def is_clean(words, t0, t1):
    """True if [t0, t1] starts at a sentence start (or in a pause) and ends on a finished sentence (or in a pause
    after one), judged by the current rules. Used to re-cut only the clips an improvement to the rules would fix."""
    S = lines([w for w in words if t0 - 60 <= w["s"] <= t1 + 60])
    if not S:
        return True
    k = _at(S, t1 - 0.05)
    s = S[k]
    if s["s"] < t1 - 0.05 and t1 < s["e"] - 0.15:
        return False                                 # ends inside a sentence
    if s["e"] <= t1 + 0.15 and not s["end_ok"] and k + 1 < len(S) and S[k + 1]["s"] - t1 < 8.0:
        return False                                 # ends after a line that isn't finished
    ks = _at(S, t0 + 0.05)
    return not (S[ks]["s"] < t0 - 0.15 and t0 < S[ks]["e"])


def ends_clean(words, t1):
    """True if a clip ending at t1 ends on a finished sentence (for checks and tests)."""
    S = lines(words)
    k = _at(S, t1 - 0.3) if S else None
    return bool(S) and abs(S[k]["e"] - t1) < 0.6 and S[k]["end_ok"]
