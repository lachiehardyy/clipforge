"""Clips start on a clean sentence and end after the payoff, on a finished sentence (cutpoints.py)."""
import json

import numpy as np

import cutpoints
import db
import engine
import pipeline
from helpers import clip, me, project


def say(t, text, step=0.3, gap=0.0):
    """Words for `text` starting at t, one every `step` seconds. -> (words, time after the last word + gap)"""
    out = []
    for w in text.split():
        out.append({"w": w, "s": round(t, 2), "e": round(t + step - 0.05, 2)})
        t += step
    return out, t + gap


def script(lines, t=0.0):
    """[(text, pause after)] -> words"""
    out = []
    for text, pause in lines:
        ws, t = say(t, text, gap=pause)
        out += ws
    return out


FILLER = [("We were just driving around the city all day.", 0.5), ("It was honestly a pretty normal day.", 0.5)] * 3


def test_end_in_the_middle_of_a_question_runs_on_to_the_answer():
    ws = script(FILLER + [("Wait, what did you buy in Japan for seventy five hundred dollars?", 0.6),
                          ("It was a massage chair for my mom.", 0.8), ("No way bro!", 1.0)] + FILLER)
    q = next(w for w in ws if w["w"] == "Japan")
    ans = next(w for w in ws if w["w"] == "mom.")
    r = cutpoints.finalize(q["s"] - 15, q["e"], ws, 20, 60, peak_t=q["s"])
    assert r["end"] >= ans["e"] - 0.01                 # the answer is in the clip
    assert cutpoints.ends_clean(ws, r["end"])
    assert r["end"] - r["start"] >= 20 - 0.3


def test_end_mid_sentence_moves_to_the_end_of_the_sentence():
    ws = script(FILLER + [("I thought that was one of the rare ones you get at the end.", 0.9)] + FILLER)
    k = next(n for n, w in enumerate(ws) if w["w"] == "thought")
    mid = ws[k + 5]                                    # "...one of the|"
    assert mid["w"] == "the"
    r = cutpoints.finalize(mid["e"] - 21, mid["e"], ws, 20, 60)
    last = next(w for w in ws[k:] if w["w"] == "end.")
    assert abs(r["end"] - last["e"]) < 0.01


def test_start_mid_sentence_moves_back_to_its_start():
    ws = script(FILLER + [("So then my friend walked straight into the glass door.", 0.6),
                          ("Oh my god!", 0.6), ("He was fine though.", 0.8)] + FILLER)
    first = next(w for w in ws if w["w"] == "So")
    walked = next(w for w in ws if w["w"] == "walked")
    r = cutpoints.finalize(walked["s"], walked["s"] + 22, ws, 20, 60)
    assert r["start"] <= first["s"] + 0.01
    assert not any(w["s"] < r["start"] < w["e"] for w in ws)


def test_never_ends_earlier_than_the_moment_and_keeps_the_minimum():
    ws = script(FILLER * 3)
    for t0 in (5.0, 12.3, 20.0):
        r = cutpoints.finalize(t0, t0 + 21, ws, 20, 60)
        assert r["end"] >= t0 + 21 - 0.01
        assert r["end"] - r["start"] >= 19.7


def test_too_long_drops_set_up_not_the_payoff():
    ws = script([("This is a long story about the trip we took last year.", 0.5)] * 12 +
                [("And then the car just exploded!", 0.6), ("No way!", 2.5)] + FILLER)
    boom = next(w for w in ws if w["w"] == "exploded!")
    r = cutpoints.finalize(0.0, boom["e"] + 0.5, ws, 20, 40, peak_t=boom["s"])
    assert r["end"] - r["start"] <= 40.3
    assert r["end"] >= boom["e"]


def test_the_ai_can_move_the_end_to_the_payoff_line():
    ws = script(FILLER + [("Guess how much this watch cost me.", 0.6), ("Go on, guess.", 0.6),
                          ("Two hundred dollars from a gas station.", 0.8), ("I'm crying.", 0.8),
                          ("Anyway let's keep going.", 0.6)] + FILLER)
    guess = next(w for w in ws if w["w"] == "Guess")
    gas = next(w for w in ws if w["w"] == "station.")
    asked = []

    def ask(prompt):
        asked.append(prompt)
        n = [ln for ln in prompt.splitlines() if "gas station" in ln][0].split(".")[0]
        return {"setup": 1, "payoff": int(n), "why": "the price reveal"}

    r = cutpoints.finalize(guess["s"] - 12, guess["e"] + 1, ws, 20, 60, ask=ask)
    assert asked and r["by"] == "ai"
    assert r["end"] >= gas["e"] - 0.01


def test_a_bad_ai_answer_is_ignored():
    ws = script(FILLER * 4)
    for reply in ({"setup": 99, "payoff": 100}, {"nope": 1}, {"setup": 5, "payoff": 2}):
        r = cutpoints.finalize(10.0, 32.0, ws, 20, 60, ask=lambda p, reply=reply: reply)
        assert r["by"] == "rules" and r["end"] >= 32.0 - 0.01

    def boom(p):
        raise TimeoutError
    assert cutpoints.finalize(10.0, 32.0, ws, 20, 60, ask=boom)["by"] == "rules"


def test_run_on_transcripts_without_full_stops():
    words = "i just can't stop losing bro like i'm not gambling any different than i ever have bro i'm".split()
    ws, t = [], 0.0
    for w in words * 3:
        ws.append({"w": w, "s": round(t, 2), "e": round(t + 0.25, 2)})
        t += 0.3
    ws[-1] = dict(ws[-1])
    tail, _ = say(t + 5.0, "okay next round")             # a long pause: the speaker stopped
    ws += tail
    r = cutpoints.finalize(0.0, 7.0, ws, 5, 60)
    assert r["end"] >= 7.0 and abs(r["end"] - ws[len(words) * 3 - 1]["e"]) < 0.01


def test_jump_cuts_leave_the_protected_payoff_alone():
    fr = engine.DEAD_AIR["frame"]
    n = int(20 / fr)
    level = np.full(n, -20.0, dtype=np.float32)
    level[int(14 / fr):int(16 / fr)] = -70.0               # a 2 s comic pause right before the punchline
    level[int(5 / fr):int(7 / fr)] = -70.0                 # and a dull one early on
    words = [{"s": float(t), "e": float(t) + 0.4} for t in np.arange(0, 20, 0.5) if level[int(t / fr)] > -30]
    cut = engine.dead_air_plan(level, words, 0.0)
    kept = sum(b - a for a, b in cut)
    assert kept < 17
    safe = engine.dead_air_plan(level, words, 0.0, protect=[(13.5, 20.0)])
    assert any(a <= 14.2 and b >= 15.8 for a, b in safe)      # the pause before the punchline stays
    assert sum(b - a for a, b in safe) < 19                   # the dull one still goes


def test_review_queue_clips_are_recut_once(client):
    uid = me(client)
    pid = project(uid)
    pdir = pipeline.project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    ws = script(FILLER * 2 + [("Wait, what did you buy in Japan for seventy five hundred dollars?", 0.6),
                              ("It was a massage chair for my mom.", 0.8)] + FILLER * 3)
    (pdir / "transcript.json").write_text(json.dumps(ws))
    db.update("projects", pid, duration=ws[-1]["e"] + 5)
    q = next(w for w in ws if w["w"] == "Japan")
    bad = clip(pid, t0=round(q["e"] - 21, 2), t1=q["e"], judge={"total": 70, "peak_t": q["s"]})
    done = clip(pid, t0=round(q["e"] - 21, 2), t1=q["e"], decision="approved")
    for u in db.q("SELECT id FROM users"):
        db.set_setting(u["id"], pipeline.CUT_KEY, "")
    ids = pipeline.recut_review_clips()
    assert bad in ids and done not in ids
    c = db.get_clip(bad)
    assert c["t1"] > q["e"] and "massage chair" in c["transcript"]
    assert json.loads(c["judge"])["cut"]["v"] == pipeline.CUT_VERSION
    assert pipeline.payoff_protect(c)
    assert db.get_clip(done)["t1"] == q["e"]
    assert pipeline.recut_review_clips() == []            # once only


def test_a_pause_in_the_middle_of_a_sentence_is_not_an_ending():
    ws = script(FILLER + [("It's the worst slot of all time, there's no way bro one", 5.0),
                          ("more spin please bro.", 0.8), ("I'm begging you.", 1.0)] + FILLER)
    one = next(w for w in ws if w["w"] == "one")
    spin = next(w for w in ws if w["w"] == "bro.")
    assert not cutpoints.is_clean(ws, one["e"] - 21, one["e"])
    r = cutpoints.finalize(one["e"] - 21, one["e"], ws, 20, 60)
    assert r["end"] >= spin["e"] - 0.01
