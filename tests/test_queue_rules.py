"""Nothing under the quality bar reaches the Review Queue, and a stream gives at most 3 clips unless they're exceptional."""
import json
import time

import db
import stage2
from helpers import clip, me, project


def _word(n):
    return "zork" + chr(97 + n // 26) + chr(97 + n % 26) + "ish"


def _j(total):
    return {"version": "judge-1", "scores": {}, "total": total, "recommendation": "review"}


def _bar(uid, bar=76, cap=3):
    db.set_setting(uid, "quality_threshold", str(bar))
    db.set_setting(uid, "max_clips_per_stream", str(cap))


def _queue(client):
    r = client.get("/api/library?status=pending&sort=stream&limit=200").json()
    return sorted(x["score"] for x in r["clips"])


def test_the_score_you_see_is_the_one_held_to_the_bar(client):
    uid = me(client)
    _bar(uid)
    pid = project(uid)
    for s in (74, 75, 76, 81):
        clip(pid, judge=_j(s))
    assert _queue(client) == [76, 81]
    held = client.get("/api/library?status=held_back&limit=200").json()
    assert sorted(x["score"] for x in held["clips"]) == [74, 75]       # still in the Library, not deleted
    assert client.get("/api/overview").json()["awaiting_review"] == 2


def test_one_stream_gives_three_clips_not_forty(client):
    uid = me(client)
    _bar(uid)
    pid = project(uid)
    for s in (88, 87, 86, 85, 84, 83, 82, 81, 80, 79, 78, 77, 76):
        clip(pid, judge=_j(s))
    assert _queue(client) == [86, 87, 88]


def test_only_exceptional_clips_go_past_the_limit(client):
    uid = me(client)
    _bar(uid)
    pid = project(uid)
    for s in (97, 95, 93, 91, 90, 89, 85):
        clip(pid, judge=_j(s))
    assert _queue(client) == [90, 91, 93, 95, 97]       # 3, plus at most 2 more rated 90+


def test_approved_clips_count_towards_the_limit(client):
    uid = me(client)
    _bar(uid)
    pid = project(uid)
    clip(pid, judge=_j(84), decision="approved")
    clip(pid, judge=_j(83), decision="approved")
    for s in (82, 81, 80):
        clip(pid, judge=_j(s))
    assert _queue(client) == [82]


def test_each_stream_has_its_own_limit(client):
    uid = me(client)
    _bar(uid)
    a, b = project(uid), project(uid)
    for s in (80, 81, 82, 83):
        clip(a, judge=_j(s)), clip(b, judge=_j(s))
    assert _queue(client) == [81, 81, 82, 82, 83, 83]


def test_stage2_lets_only_exceptional_moments_past_the_cap():
    items = [{"row": {"id": i}, "sel": {"total": s, "start": i * 400.0, "end": i * 400.0 + 30, "text": " ".join(_word(i * 6 + k) for k in range(6))}}
             for i, s in enumerate([96, 93, 92, 91, 90, 88, 80])]
    stage2.select(items, 76, 3, relative=10, exceptional=True)
    assert sorted(it["sel"]["total"] for it in items if it["decision"][0] == "accepted") == [90, 91, 92, 93, 96]
    items2 = [dict(it) for it in items]
    stage2.select(items2, 76, 3, relative=10)
    assert sorted(it["sel"]["total"] for it in items2 if it["decision"][0] == "accepted") == [92, 93, 96]


def test_a_moment_judged_under_the_bar_after_the_cut_is_never_made(client, monkeypatch):
    import judge
    import pipeline
    uid = me(client)
    _bar(uid)
    pid = project(uid)
    db.update("projects", pid, a0=0.0, a1=600.0, duration=600.0)
    words = [{"w": f"w{i}.", "s": i * 1.0, "e": i * 1.0 + 0.8} for i in range(600)]
    d = pipeline.project_dir(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "transcript.json").write_text(json.dumps(words))
    verdicts = iter([65, 82])
    monkeypatch.setattr(judge, "evaluate_all", lambda *a, **k: _j(next(verdicts)))
    now = time.time()
    cands = [db.x("INSERT INTO candidates(project_id, idx, t0, t1, status, score, created) VALUES(?,?,?,?,?,?,?)",
                  (pid, i, t, t + 30, "accepted", 85, now)) for i, t in enumerate((100.0, 300.0))]
    picks = [{"start": t, "end": t + 30, "auto_title": "t", "total": 85, "subs": {}, "reasons": [], "flags": [], "text": "x",
              "peak_t": t + 15, "candidate_id": cid} for t, cid in zip((100.0, 300.0), cands)]
    ids = pipeline._create_clips(pid, picks, {}, 0)
    assert len(ids) == 1 and db.get_clip(ids[0])["score"] == 82
    assert db.get_clip(ids[0])["candidate_id"] == cands[1]
    lost = db.q("SELECT * FROM candidates WHERE id=?", (cands[0],), one=True)
    assert lost["status"] == "rejected" and "65" in lost["reason"] and lost["clip_id"] is None
    assert db.q("SELECT clip_id FROM candidates WHERE id=?", (cands[1],), one=True)["clip_id"] == ids[0]
    # a moment you add yourself from the rejected list is made whatever it scores
    monkeypatch.setattr(judge, "evaluate_all", lambda *a, **k: _j(60))
    assert len(pipeline._create_clips(pid, picks[:1], {}, 5, gate=False)) == 1
