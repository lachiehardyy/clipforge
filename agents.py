"""Stage 2 specialists. Each one looks at the same shared case file for one shortlisted moment and posts what it found to the
case's blackboard; the Viral Clip Selection agent reads all of it and decides.

   ConversationHumour   what is said: set-up and punchline, banter, slang, whether the clip makes sense on its own
   AudioReaction        how it sounds: shouting, sudden spikes, laughter-like bursts without words, the pause before a payoff
   Visual               what is on screen: faces, sudden motion, cuts (and, if you set up a local vision model, a description)
   ViralSelector        weighs the three, scores the eight criteria out of 100, and picks the best start and end

These are measured, rule-based analysts running on the better transcript and the surrounding footage. If a local AI
(built in, or Ollama) is set up in Settings it is asked for a second opinion and blended in, and the clip card says so.
"""
import re
import subprocess
import threading

import numpy as np

import engine
import localai
import scoring
from scoring import BORING_RE, CONFLICT_RE, FILLER_RE, GENZ_RE, LAUGH_RE, MONEY_RE, PRONOUN_START, REACT_RE, WEAK_START

AGENTS = [("conversation", "Conversation & Humour Analyst"), ("audio", "Audio & Reaction Analyst"),
          ("visual", "Visual Analysis Agent"), ("selector", "Viral Clip Selection Agent")]
AGENT_NAME = dict(AGENTS)

CRITERIA = [("hook", "Opening hook", 0.15), ("entertainment", "Entertainment value", 0.22), ("retention", "Retention potential", 0.12),
            ("engagement", "Engagement potential", 0.10), ("context", "Context & clarity", 0.12), ("payoff", "Strength of payoff", 0.14),
            ("shortform", "Short-form suitability", 0.07), ("campaign", "Campaign eligibility", 0.08)]


def _c(v):
    return int(max(0, min(100, round(v))))


class Case:
    """Everything the specialists share about one moment. `board` is the blackboard they post to."""

    def __init__(self, cand, words, energy, brief, target, trend_re, limits, visual=None, host=None, model=None, vision_model=None,
                 vision_host=None):
        self.cand = cand                          # the Stage 1 record
        self.words = words                        # the better transcript, covering the moment and its surroundings
        self.energy = energy
        self.brief, self.target, self.trend_re = brief, target, trend_re
        self.lo, self.hi = limits                 # allowed clip length (campaign limits or sensible defaults)
        self.visual = visual                      # {"path","offset"} of a small picture-bearing copy, or None
        self.host, self.model, self.vision_model = host, model, vision_model
        self.vision_host = vision_host or host      # the vision model can live elsewhere (built in vs Ollama)
        self.board, self.lock = {}, threading.Lock()
        self.t0, self.t1 = cand["start"], cand["end"]
        self.sents = scoring.to_sentences(words) if words else []
        end = max([self.t1 + 5] + [w["e"] for w in words[-1:]])
        self.tl = scoring.build_timeline(words, energy, (brief or {}).get("style"), t_end=end, signals=(brief or {}).get("_signals"))

    def post(self, who, finding):
        with self.lock:
            self.board[who] = finding

    def get(self, who):
        with self.lock:
            return self.board.get(who)

    # sentence helpers ------------------------------------------------------------------
    def span(self, t0, t1):
        """Index range of the sentences that lie inside [t0, t1] (a little slack either side)."""
        idx = [k for k, s in enumerate(self.sents) if s["s"] >= t0 - 0.35 and s["e"] <= t1 + 0.35]
        return (idx[0], idx[-1]) if idx else None

    def candidate_for(self, i, j):
        S = self.sents
        ws = [w for s in S[i:j + 1] for w in s["words"]]
        return {"start": S[i]["s"], "end": S[j]["e"], "dur": S[j]["e"] - S[i]["s"], "words": ws,
                "text": " ".join(w["w"] for w in ws), "first": " ".join(w["w"] for w in S[i]["words"]),
                "last": " ".join(w["w"] for w in S[j]["words"]), "gap_before": S[i]["gap_before"],
                "clean_start": S[i]["gap_before"] >= 0.25 or bool(i and S[i - 1]["clean_end"]),
                "clean_end": S[j]["clean_end"], "peak_t": self.cand.get("peak_t"), "title": "", "reason": "", "llm": None}


# ---------------------------------------------------------------- 1. conversation and humour

def conversation(case):
    f = {"agent": "conversation", "notes": []}
    sp = case.span(case.t0, case.t1)
    if not sp:
        f.update(humour=20, clarity=30, hook_text=30, rescored=None, notes=["No clear speech was found in this moment."])
        return f
    i, j = sp
    S = case.sents
    cand = case.candidate_for(i, j)
    scoring.score_candidate(cand, case.target, case.trend_re, case.tl, case.brief)       # the same scoring, on the better transcript
    f["rescored"] = {"subs": cand["subs"], "total": cand["total"], "reasons": cand["reasons"], "flags": cand["flags"],
                     "peak_t": cand["peak_t"], "title": cand["auto_title"]}
    a, b = int(cand["start"]), int(cand["end"]) + 1
    tl = case.tl
    n_laugh, n_react = float(tl["laugh"][a:b].sum()), float(tl["react"][a:b].sum())
    n_genz, n_conf = float(tl["genz"][a:b].sum()), float(tl["conflict"][a:b].sum())
    n_money = float(tl["money"][a:b].sum())
    inside = S[i:j + 1]
    # banter: three or more short lines in quick succession
    short_run, best_run = 0, 0
    for s in inside:
        if len(s["words"]) <= 8 and s["gap_before"] < 1.2:
            short_run += 1
            best_run = max(best_run, short_run)
        else:
            short_run = 0
    banter = best_run >= 3
    # set-up -> punchline: the hottest line is short and comes after a longer line (or a question)
    heat = [float(tl["heat"][int(s["s"]):int(s["e"]) + 1].max()) if int(s["e"]) + 1 > int(s["s"]) else 0.0 for s in inside]
    pk = int(np.argmax(heat)) if heat else 0
    punch = inside[pk]
    setup = inside[pk - 1] if pk > 0 else None
    has_setup = bool(setup and (len(setup["words"]) >= 6 or setup["words"][-1]["w"].endswith("?")) and len(punch["words"]) <= 14)
    punch_text = " ".join(w["w"] for w in punch["words"])
    f["punchline"] = punch_text[:140]
    humour = 22 + min(n_laugh, 3) * 11 + (16 if has_setup and heat[pk] >= 1.5 else 0) + (10 if banter else 0) \
        + min(n_genz, 5) * 3.5 + min(n_react, 6) * 2.5 + min(n_conf, 3) * 3
    if case.brief and case.brief.get("_wre"):
        hits = {m.group(0).lower() for m in case.brief["_wre"].finditer(cand["text"])}
        humour += min(len(hits), 3) * 8
        f["brief_hits"] = sorted(hits)
    if BORING_RE.search(cand["text"]):
        humour -= 15
    f["humour"] = _c(humour)
    if has_setup:
        f["notes"].append("Clear set-up then punchline")
    if banter:
        f["notes"].append("Quick back-and-forth")
    if n_laugh:
        f["notes"].append("Laughter in the words")
    # clarity: could someone who has not seen the stream follow it?
    clarity = 70
    first = inside[0]["words"][0]["w"]
    needs_before = bool(WEAK_START.match(first) or PRONOUN_START.match(first))
    if needs_before:
        clarity -= 18
    if not cand["clean_start"]:
        clarity -= 10
    if not cand["clean_end"]:
        clarity -= 14
    if any(w["w"].endswith("?") for s in inside[:2] for w in s["words"]):
        clarity += 6
    if len(FILLER_RE.findall(cand["text"])) / max(len(cand["words"]), 1) > 0.06:
        clarity -= 8
    if BORING_RE.search(cand["first"]):
        clarity -= 12
    nouns = set(w.lower() for w in re.findall(r"\b[A-Za-z]{5,}\b", cand["text"]))
    if len(nouns) < 4:
        clarity -= 12
    f["clarity"] = _c(clarity)
    f["hook_text"] = cand["subs"]["hook"]
    f["needs_context"] = needs_before
    f["span"] = [i, j]
    f["peak_sentence"] = int(i + pk)
    if needs_before:
        f["notes"].append("Starts by pointing at something said earlier, so the context before it was checked")
    return f


# ---------------------------------------------------------------- 2. audio and reaction

def audio(case):
    f = {"agent": "audio", "notes": []}
    tl = case.tl
    a, b = max(0, int(case.t0)), int(case.t1) + 1
    loud = tl["loud"][a:b]
    talk = tl["talk"][a:b]
    if len(loud) == 0 or not case.energy or not case.energy.get("db"):
        f.update(energy=30, notes=["No audio level data for this moment."])
        return f
    e = case.energy
    step = float(e.get("step", 0.5))
    db = np.array(e["db"], dtype=float)
    t0e = float(e.get("t0", 0.0))
    per = {}
    for k, v in enumerate(db):
        s = int(t0e + k * step)
        per[s] = max(per.get(s, -90.0), v)
    secs = np.array([per.get(t, -90.0) for t in range(a, b)])
    peak_i = int(np.argmax(loud)) if loud.max() > 0 else int(np.argmax(secs))
    peak_t = a + peak_i
    loud_peak = float(loud.max())
    shout = int((loud > 0.8).sum())
    # sudden spike: a second that is far louder than the five before it
    surprise = False
    for k in range(5, len(secs)):
        if secs[k] > -60 and secs[k] - float(np.median(secs[k - 5:k])) >= 10:
            surprise = True
            break
    # loud seconds with no words are laughing, screaming or the crowd
    nonspeech = int(((loud > 0.6) & (talk == 0)).sum())
    pause_before = False
    for k in range(max(1, peak_i - 3), peak_i):
        if k < len(secs) and secs[k] < float(np.percentile(secs, 25)) and peak_i - k <= 3 and loud_peak >= 0.8:
            pause_before = True
    dead = float((talk == 0).sum()) / max(len(talk), 1)
    # where the energy comes back down after the peak: the natural end
    settle = None
    for k in range(peak_i + 1, len(loud) - 1):
        if loud[k] < 0.3 and loud[k + 1] < 0.3:
            settle = a + k
            break
    score = 20 + min(loud_peak, 2.5) / 2.5 * 35 + min(shout, 8) * 3 + (12 if surprise else 0) + min(nonspeech, 4) * 5 \
        + (8 if pause_before else 0)
    f.update(energy=_c(score), loud_peak=round(loud_peak, 2), shout_secs=shout, surprise=surprise, nonspeech_secs=nonspeech,
             pause_before=pause_before, dead_air=round(dead, 2), peak_t=peak_t, settle_t=settle)
    if loud_peak >= 1.2:
        f["notes"].append("Loud, high-energy peak")
    if surprise:
        f["notes"].append("Sudden jump in volume")
    if nonspeech:
        f["notes"].append(f"{nonspeech}s of loud sound with no words (laughing or screaming)")
    if pause_before:
        f["notes"].append("A beat of quiet right before the peak")
    if dead > 0.45:
        f["notes"].append("A lot of silence")
    return f


# ---------------------------------------------------------------- 3. visual

def _frames(path, t0, t1, fps=2):
    r = subprocess.run([engine.ffmpeg(), "-loglevel", "error", "-ss", f"{max(0.0, t0):.2f}", "-t", f"{max(1.0, t1 - t0):.2f}",
                        "-i", str(path), "-vf", f"fps={fps},scale=64:36,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    n = 64 * 36
    if len(r.stdout) < n * 3:
        return None
    return np.frombuffer(r.stdout[:len(r.stdout) // n * n], dtype=np.uint8).reshape(-1, n).astype(np.float32)


def _vision_llm(host, model, jpgs):
    prompt = ("These frames are from a streamer's video. In one sentence say what is visibly happening, and score from 0-100 how "
              'visually interesting or funny it is for a short clip. Reply as JSON only: {"what":"...","score":0}')
    return localai.ask(host, model, prompt, images=jpgs, temperature=0.2, max_tokens=150, timeout=240)


def visual(case):
    f = {"agent": "visual", "notes": []}
    v = case.visual
    if not v:
        f.update(available=False, score=None, notes=["No picture was examined for this moment (it ranked below the strongest moments, so no video was fetched for it, or the source has no small video version)."])
        return f
    off = v["offset"]
    t0, t1 = case.t0 - off, case.t1 - off
    fr = _frames(v["path"], t0, t1)
    motion, spike, cuts = None, None, 0
    if fr is not None and len(fr) >= 6:
        d = np.abs(np.diff(fr, axis=0)).mean(axis=1)
        motion = float(np.median(d))
        base = max(float(np.median(d)), 0.4)
        spike = float(d.max()) / base
        cuts = int((d > max(12.0, base * 5)).sum())
        f["motion"] = round(motion, 2)
        f["spike"] = round(spike, 1)
    faces = engine.detect_faces(v["path"], t0, t1)
    presence = len(faces) / 8.0
    size = float(np.median([x[2] for x in faces])) if faces else 0.0
    score = 35 + presence * 16 + (6 if size >= 0.12 else 0)
    if spike:
        score += min(spike, 6.0) / 6.0 * 24
    score += min(cuts, 6) * 2.5
    f.update(available=True, faces=round(presence, 2), face_size=round(size, 2), cuts=cuts)
    f["framing"] = "face-led (works well as vertical)" if size >= 0.12 else "facecam or wide scene (split / blur layouts)" if faces else "no face (gameplay or screen)"
    if spike and spike >= 2.5:
        f["notes"].append("Sudden change on screen")
    if presence >= 0.5:
        f["notes"].append("Streamer's face is visible")
    if case.vision_host and case.vision_model:
        try:
            import tempfile
            from pathlib import Path
            jp = []
            with tempfile.TemporaryDirectory() as td:
                peak = case.cand.get("peak_t") or (case.t0 + case.t1) / 2
                for k, tt in enumerate((case.t0 + 1, peak, case.t1 - 1)):
                    p = Path(td) / f"{k}.jpg"
                    engine.thumbnail(v["path"], max(0.0, tt - off), p, width=512)
                    jp.append(p.read_bytes())
            d2 = _vision_llm(case.vision_host, case.vision_model, jp)
            score = 0.6 * score + 0.4 * float(d2.get("score", score))
            f["vision"] = str(d2.get("what", ""))[:200]
            f["notes"].append("Vision model: " + f["vision"])
        except Exception:
            pass
    f["score"] = _c(score)
    return f


# ---------------------------------------------------------------- 4. viral clip selection

def _fit_length(case, i, j, peak_t):
    """Trim or extend (whole sentences only) so the clip fits its length limits. -> (i, j, ok)"""
    S, lo, hi = case.sents, case.lo, case.hi
    dur = lambda: S[j]["e"] - S[i]["s"]
    guard = 0
    while dur() > hi and guard < 60:
        guard += 1
        # drop whichever end is further from the peak, as long as the peak stays inside
        if peak_t is not None and (peak_t - S[i]["s"]) >= (S[j]["e"] - peak_t) and i < j and S[i + 1]["s"] <= peak_t - 1.5:
            i += 1
        elif j > i and S[j - 1]["e"] >= (peak_t or 0) + 0.5:
            j -= 1
        elif i < j and S[i + 1]["s"] <= (peak_t if peak_t is not None else S[j]["e"]) - 1.0:
            i += 1
        else:
            break
    while dur() < lo and guard < 120:
        guard += 1
        if i > 0 and S[i]["s"] - S[i - 1]["e"] < 4 and S[j]["e"] - S[i - 1]["s"] <= hi:
            i -= 1
        elif j < len(S) - 1 and S[j + 1]["s"] - S[j]["e"] < 4 and S[j + 1]["e"] - S[i]["s"] <= hi:
            j += 1
        else:
            break
    return i, j, lo - 0.3 <= dur() <= hi + 0.3


def refine_bounds(case, conv, aud):
    """The best start and end: never mid-sentence, include the set-up when the moment depends on it, and end just after the
    reaction. -> (t0, t1, notes, eligible_length)"""
    S = case.sents
    notes = []
    if not conv or not conv.get("span"):
        return case.t0, case.t1, notes, True
    i, j = conv["span"]
    i0, j0 = i, j
    peak_t = (conv.get("rescored") or {}).get("peak_t") or case.cand.get("peak_t")
    # start: pull in the line before when this one only makes sense after it (but never more than ~18 s earlier)
    if conv.get("needs_context"):
        for _ in range(2):
            if i > 0 and S[i]["s"] - S[i - 1]["e"] < 3.0 and case.t0 - S[i - 1]["s"] <= 18:
                i -= 1
                if not (WEAK_START.match(S[i]["words"][0]["w"]) or PRONOUN_START.match(S[i]["words"][0]["w"])):
                    break
        if i < i0:
            notes.append("Started earlier to include the set-up")
    # start: skip an intro/housekeeping first line when the next one is the real start
    while i < j - 1 and BORING_RE.search(" ".join(w["w"] for w in S[i]["words"])) and peak_t and S[i + 1]["s"] <= peak_t - 2.5:
        i += 1
        notes.append("Skipped a housekeeping line at the start")
    # end: keep going through the reaction (short lines that are reactions or laughter), up to a few seconds after the peak
    if peak_t is not None:
        limit = peak_t + 11
        settle = (aud or {}).get("settle_t")
        while j < len(S) - 1 and S[j + 1]["s"] - S[j]["e"] < 1.4 and S[j + 1]["e"] <= limit:
            nxt = " ".join(w["w"] for w in S[j + 1]["words"])
            reactionish = len(S[j + 1]["words"]) <= 6 and (REACT_RE.search(nxt) or LAUGH_RE.search(nxt) or "!" in nxt)
            before_settle = settle is not None and S[j]["e"] < settle - 0.5 and S[j + 1]["s"] <= settle
            if reactionish or before_settle or S[j]["e"] < peak_t + 1.5:
                j += 1
            else:
                break
        # then drop trailing lines that are only filler once the energy has settled
        while j > i and S[j]["e"] > peak_t + 3 and (len(S[j]["words"]) <= 3 and not REACT_RE.search(" ".join(w["w"] for w in S[j]["words"]))
                                                     and not S[j]["clean_end"]):
            j -= 1
    i, j, ok = _fit_length(case, i, j, peak_t)
    if j > j0:
        notes.append("Ends after the reaction")
    return S[i]["s"], S[j]["e"], notes, ok


def selector(case):
    f = {"agent": "selector", "notes": []}
    conv, aud, vis = case.get("conversation") or {}, case.get("audio") or {}, case.get("visual") or {}
    t0, t1, bnotes, len_ok = refine_bounds(case, conv, aud)
    if (t1 - t0) < case.lo:
        # the minimum length is a hard rule (Settings or the campaign): widen the moment rather than ship a short clip
        t_max = max([t1] + [w["e"] for w in (case.words or [])[-1:]]) + 1.0
        t0, t1 = scoring.widen_to_min(t0, t1, case.lo, case.words or [], 0.0, t_max, case.hi)
        if t1 - t0 >= case.lo - 0.3:
            len_ok = len_ok or (t1 - t0) <= case.hi + 0.3
            bnotes = bnotes + [f"Widened to your {case.lo:.0f} s minimum length"]
    f["start"], f["end"], f["notes"] = round(t0, 2), round(t1, 2), bnotes
    rs = conv.get("rescored")
    # re-score the exact final window (it may have moved)
    sp = case.span(t0, t1)
    subs, reasons, flags, peak_t, title = (rs or {}).get("subs") or case.cand["subs"], (rs or {}).get("reasons") or [], \
        (rs or {}).get("flags") or [], (rs or {}).get("peak_t"), (rs or {}).get("title")
    if sp:
        c2 = case.candidate_for(*sp)
        scoring.score_candidate(c2, case.target, case.trend_re, case.tl, case.brief)
        subs, reasons, flags, peak_t, title = c2["subs"], c2["reasons"], c2["flags"], c2["peak_t"], c2["auto_title"]
        f["text"] = c2["text"]
        f["words"] = c2["words"]
        f["clean"] = [c2["clean_start"], c2["clean_end"]]
    dur = t1 - t0
    humour, clarity = conv.get("humour", 40), conv.get("clarity", 50)
    energy = aud.get("energy", 35)
    vscore = vis.get("score")
    first3 = case.tl["loud"][int(t0):int(t0) + 4]
    hook = subs["hook"] + (min(float(first3.max()) if len(first3) else 0.0, 2.0) * 5 if first3 is not None else 0) \
        + (3 if vis.get("faces", 0) >= 0.5 else 0)
    ent = (0.45 * humour + 0.35 * energy + 0.20 * vscore) if vscore is not None else (0.55 * humour + 0.45 * energy)
    prof = _profile(case)
    if prof.calm:            # talking content (podcasts, lessons, stories): what is said matters more than how loud it is
        ent = 0.4 * ent + 0.6 * subs["value"]
    elif prof.signals:       # other specialised profiles: their own kind of moment counts towards entertainment too
        ent = 0.7 * ent + 0.3 * subs["value"]
    # volume is not a moment: loud stretches with no joke, story, argument or surprise don't count as entertaining
    import judge as _judge
    loud_only, _why = _judge.substance(f.get("text") or case.cand.get("text") or "")
    shouty = aud.get("shout_secs", 0) >= 3 or aud.get("loud_peak", 0) >= 1.2
    if loud_only or (shouty and humour < 45 and not conv.get("punchline") and subs["value"] < 55):
        ent -= 15
        flags = ["Loud, but nothing much happens (no joke, story or surprise)"] + list(flags or [])
    dead = aud.get("dead_air", 0.2)
    pace = len(f.get("words") or []) / max(dur, 1.0)
    retention = 0.5 * subs["flow"] + 0.2 * (100 - min(100, dead * 160)) + 0.15 * (100 if 2.0 <= pace <= 4.5 else 55) \
        + 0.15 * (100 if (dur <= 45) else 75 if dur <= 70 else 50)
    if vscore is not None and vis.get("spike", 0) >= 2:
        retention += 5
    quotes = len([s for s in re.split(r"(?<=[.!?])\s+", f.get("text") or "") if 2 <= len(s.split()) <= 9 and (REACT_RE.search(s) or "!" in s)])
    engagement = 0.5 * subs["trend"] + 0.2 * min(100, quotes * 30 + 25) + 0.15 * (100 if CONFLICT_RE.search(f.get("text") or "") or
                                                                                  MONEY_RE.search(f.get("text") or "") else 45) \
        + 0.15 * (100 if conv.get("brief_hits") else 50)
    after = (t1 - peak_t) if peak_t is not None else None
    pp = ((peak_t - t0) / max(dur, 1.0)) if peak_t is not None else None
    payoff = 35
    if pp is not None:
        payoff += 20 if 0.3 <= pp <= 0.85 else 8 if pp < 0.3 else 0
    if after is not None:
        payoff += 18 if 1.0 <= after <= 9.0 else (-10 if after > 14 else 0)
    payoff += 12 if aud.get("surprise") or aud.get("pause_before") else 0
    payoff += 10 if conv.get("punchline") and conv.get("humour", 0) >= 55 else 0
    payoff += 8 if aud.get("nonspeech_secs") else 0
    context = 0.65 * clarity + 0.35 * (100 if all(f.get("clean", [True, True])) else 55)
    if flags and any("Starts mid" in x or "Ends mid" in x for x in flags):
        context -= 12
    short = 40
    short += 25 if 12 <= dur <= 50 else 12 if dur <= 75 else 0
    short += 15 if all(f.get("clean", [True, True])) else 0
    short += 10 if (vscore is None or vis.get("faces", 0) >= 0.3 or vis.get("spike", 0) >= 2) else 0
    short -= 20 if BORING_RE.search(f.get("text") or "") else 0
    # campaign eligibility
    camp, why = 100, []
    if not len_ok:
        camp = 0
        why.append(f"can't be cut to the campaign length ({case.lo:.0f}–{case.hi:.0f} s) without losing the payoff")
    avoid = ((case.brief or {}).get("_are"))
    if avoid and avoid.search(f.get("text") or ""):
        camp = 0
        why.append("mentions something the instructions say to avoid")
    crit = {"hook": _c(hook), "entertainment": _c(ent), "retention": _c(retention), "engagement": _c(engagement),
            "context": _c(context), "payoff": _c(payoff), "shortform": _c(short), "campaign": camp}
    total = _c(sum(crit[k] * w for k, _l, w in CRITERIA))
    llm = None
    if case.host and case.model and f.get("text"):
        try:
            d = scoring._judge(case.host, case.model, f["text"], (case.brief or {}).get("text") or "", prof.key)
            llm = _c((float(d.get("hook", 50)) + float(d.get("flow", 50)) + 2 * float(d.get("value", 50)) + float(d.get("trend", 50))) / 5)
            total = _c(0.5 * total + 0.5 * llm)
            if d.get("title"):
                title = str(d["title"])[:90]
            if d.get("reason"):
                reasons = [str(d["reason"])] + reasons[:3]
        except Exception:
            llm = None
    f.update(criteria=crit, total=total, eligible=camp > 0, ineligible_why=why, llm=llm, reasons=reasons[:5], flags=flags[:3],
             title=title or case.cand.get("title"), peak_t=peak_t, subs=subs)
    return f


def _profile(case):
    import clip_profiles
    return clip_profiles.get((case.brief or {}).get("profile_key"))


RUNNERS = {"conversation": conversation, "audio": audio, "visual": visual}
