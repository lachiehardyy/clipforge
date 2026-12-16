"""The minimum clip length (Settings or campaign) is a hard rule: no finished clip is shorter than it."""
import json

import numpy as np

import agents
import db
import engine
import pipeline
import scoring
from helpers import clip, me, project


def _words(t0, t1, step=0.5):
    out, t, k = [], t0, 0
    while t < t1:
        k += 1
        out.append({"w": "word." if k % 8 == 0 else "word", "s": round(t, 2), "e": round(t + 0.4, 2)})
        t += step
    return out


def test_widen_reaches_the_minimum_and_keeps_whole_words():
    ws = _words(0, 120)
    a, b = scoring.widen_to_min(50.0, 56.0, 20, ws, 0.0, 120.0, 60)
    assert b - a >= 20 and a <= 50 and b >= 56
    assert not any(w["s"] < a < w["e"] or w["s"] < b < w["e"] for w in ws)


def test_widen_stays_inside_the_recording():
    ws = _words(0, 30)
    a, b = scoring.widen_to_min(2.0, 8.0, 20, ws, 0.0, 30.0, 60)
    assert a >= 0 and b - a >= 20
    a, b = scoring.widen_to_min(22.0, 28.0, 20, ws, 0.0, 30.0, 60)
    assert b <= 30 and b - a >= 20


def test_long_enough_is_untouched():
    assert scoring.widen_to_min(10.0, 40.0, 20) == (10.0, 40.0)


def test_dead_air_cutting_never_goes_under_the_minimum():
    fr = engine.DEAD_AIR["frame"]
    n = int(26 / fr)                       # 26 s of clip: talk, with five 2 s pauses
    level = np.full(n, -20.0, dtype=np.float32)
    words = []
    for k in range(5):
        a = int((3 + k * 5) / fr)
        level[a:a + int(2 / fr)] = -70.0
    for t in np.arange(0, 26, 0.5):
        if level[int(t / fr)] > -30:
            words.append({"s": float(t), "e": float(t) + 0.4})
    full = engine.dead_air_plan(level, words, 0.0)
    assert full and sum(b - a for a, b in full) < 20         # every pause out would take it under 20 s
    kept = engine.dead_air_plan(level, words, 0.0, min_keep=20.0)
    assert kept is None or sum(b - a for a, b in kept) >= 20


def test_the_selector_widens_a_short_moment():
    ws = _words(0, 200)
    cand = {"start": 100.0, "end": 106.0, "subs": {"hook": 50, "value": 50, "flow": 50}, "peak_t": 103.0, "text": "x"}
    case = agents.Case(cand, ws, None, {}, 30.0, None, (20.0, 60.0))
    f = agents.selector(case)
    assert f["end"] - f["start"] >= 19.7


def test_short_review_clips_are_widened_once(client):
    uid = me(client)
    pid = project(uid)
    pdir = pipeline.project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "transcript.json").write_text(json.dumps(_words(0, 300)))
    db.update("projects", pid, duration=300)
    short = clip(pid, t0=100.0, t1=106.0)
    cut = clip(pid, t0=150.0, t1=175.0)
    db.update("clips", cut, jumpcut=json.dumps({"cuts": 4, "removed": 12, "length": 13.0}))
    fine = clip(pid, t0=200.0, t1=230.0)
    done = clip(pid, t0=250.0, t1=255.0, decision="approved")
    ids = pipeline.fix_short_review_clips(render=False)
    assert short in ids and cut in ids and fine not in ids and done not in ids
    c = db.get_clip(short)
    assert c["t1"] - c["t0"] >= 20 and c["transcript"].startswith("word")
    assert db.get_clip(done)["t1"] - db.get_clip(done)["t0"] == 5
    assert db.get_clip(cut)["t0"] == 150.0           # long enough already: only re-rendered with the pauses it needs
    assert pipeline.fix_short_review_clips(render=False) == [cut]   # (re-render is what fixes this one)
