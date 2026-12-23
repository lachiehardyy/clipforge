"""Hand trims in the Review Queue: recorded, learned from (cut points, AI examples), and the wide preview around each clip."""
import json
import time
from pathlib import Path

import db
from helpers import clip, me, project


def _words(t0=0.0, t1=120.0, step=0.5):
    out, t = [], t0
    while t < t1:
        out.append({"w": f"w{int(t * 10)}", "s": round(t, 2), "e": round(t + step * 0.8, 2)})
        t += step
    return out


def _proj(uid, creator_id=None):
    pid = project(uid, creator_id=creator_id)
    db.update("projects", pid, a0=0.0, a1=120.0, duration=120.0)
    import pipeline
    d = pipeline.project_dir(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "transcript.json").write_text(json.dumps(_words()))
    return pid


def test_rerender_records_the_trim_against_clipforges_cut(client, monkeypatch):
    import pipeline
    monkeypatch.setattr(pipeline, "submit", lambda *a, **k: None)          # no real render in this test
    uid = me(client)
    pid = _proj(uid)
    cid = clip(pid, t0=40.0, t1=70.0, judge={"total": 80, "profile": {"key": "genz_comedy", "name": "Gen Z"}, "best_fit": "genz_comedy"})
    r = client.post(f"/api/clips/{cid}/render", json={"start": 37.0, "end": 75.0, "layout": "auto", "captions": True})
    assert r.status_code == 200, r.text
    row = db.q("SELECT * FROM trims WHERE clip_id=?", (cid,), one=True)
    assert (row["auto_t0"], row["auto_t1"]) == (40.0, 70.0) and row["profile_key"] == "genz_comedy"
    assert abs(row["t0"] - 37.0) < 0.6 and abs(row["t1"] - 75.0) < 0.6
    db.update("clips", cid, status="ready")
    client.post(f"/api/clips/{cid}/render", json={"start": 36.0, "end": 74.0, "layout": "auto", "captions": True})
    row = db.q("SELECT * FROM trims WHERE clip_id=?", (cid,), one=True)
    assert (row["auto_t0"], row["auto_t1"]) == (40.0, 70.0) and row["edits"] == 2      # the first cut stays the reference
    # a re-render without moving the cut is not a trim
    cid2 = clip(pid, t0=10.0, t1=35.0)
    client.post(f"/api/clips/{cid2}/render", json={"start": 10.0, "end": 35.0, "layout": "auto", "captions": True})
    assert not db.q("SELECT id FROM trims WHERE clip_id=?", (cid2,), one=True)


def _trim(uid, pid, creator_id, ds, de, decision=None):
    cid = clip(pid, t0=40.0, t1=70.0, decision=decision)
    db.x("INSERT INTO trims(user_id, clip_id, project_id, creator_id, auto_t0, auto_t1, t0, t1, created, updated) "
         "VALUES(?,?,?,?,?,?,?,?,?,?)", (uid, cid, pid, creator_id, 40.0, 70.0, 40.0 + ds, 70.0 + de, time.time(), time.time()))


def test_offsets_need_a_few_trims_and_are_cautious(client):
    import trimlearn
    uid = me(client)
    pid = _proj(uid)
    for _ in range(4):
        _trim(uid, pid, None, -3.0, 4.0)
    assert trimlearn.offsets(uid) is None                        # 4 trims: not yet
    _trim(uid, pid, None, -3.0, 4.0)
    off = trimlearn.offsets(uid)
    assert off["scope"] == "all" and off["n"] == 5
    assert -3.0 < off["start"] < -1.0 and 1.5 < off["end"] < 4.0      # held back while there are few examples
    _trim(uid, pid, None, 30.0, 30.0, decision="rejected")      # rejected clips' trims don't count
    assert trimlearn.offsets(uid)["n"] == 5
    for _ in range(40):
        _trim(uid, pid, None, -20.0, 20.0)
    off = trimlearn.offsets(uid)
    assert off["start"] == -trimlearn.MAX_NUDGE and off["end"] == trimlearn.MAX_NUDGE   # never more than 8 s


def test_offsets_prefer_the_creators_own_trims(client):
    import trimlearn
    uid = me(client)
    cr = db.x("INSERT INTO creators(user_id, name, platform, handle, created) VALUES(?,?,?,?,?)", (uid, "Jason", "kick", "j", time.time()))
    pid = _proj(uid, creator_id=cr)
    for _ in range(6):
        _trim(uid, pid, None, -4.0, 0.0)
    for _ in range(4):
        _trim(uid, pid, cr, 0.0, 6.0)
    off = trimlearn.offsets(uid, creator_id=cr)
    assert off["scope"] == "creator" and off["start"] == 0.0 and off["end"] > 2.0


def test_adjust_pick_moves_and_snaps_to_words_and_keeps_the_moment(client, monkeypatch):
    import trimlearn
    monkeypatch.setattr(trimlearn, "offsets", lambda *a, **k: {"start": -2.3, "end": 3.1, "n": 9, "scope": "all"})
    words = _words()
    c = {"start": 40.0, "end": 70.0, "peak_t": 60.0, "text": "x", "reasons": []}
    out, note = trimlearn.adjust_pick(c, 1, None, None, words)
    assert note and "9 trims" in note
    assert any(abs(w["s"] - out["start"]) < 1e-6 for w in words) and any(abs(w["e"] - out["end"]) < 1e-6 for w in words)
    assert 37.0 <= out["start"] <= 38.5 and 72.5 <= out["end"] <= 73.6
    assert out["text"].startswith("w") and out["words"]
    # a nudge that would cut the peak out is not applied
    monkeypatch.setattr(trimlearn, "offsets", lambda *a, **k: {"start": 8.0, "end": -8.0, "n": 9, "scope": "all"})
    c2 = {"start": 40.0, "end": 55.0, "peak_t": 41.0, "text": "x"}
    assert trimlearn.adjust_pick(c2, 1, None, None, words) == (c2, None)


def test_create_clips_uses_learned_offsets(client, monkeypatch):
    import pipeline
    import trimlearn
    monkeypatch.setattr(trimlearn, "offsets", lambda *a, **k: {"start": -2.0, "end": 2.0, "n": 7, "scope": "all"})
    uid = me(client)
    pid = _proj(uid)
    pick = {"start": 40.0, "end": 70.0, "auto_title": "t", "total": 80, "subs": {"hook": 70, "flow": 70, "value": 70, "trend": 70},
            "reasons": [], "flags": [], "text": "words here", "peak_t": 55.0}
    ids = pipeline._create_clips(pid, [pick], {}, 0, gate=False)     # about the cut, not the quality bar
    c = db.get_clip(ids[0])
    assert c["t0"] < 39.0 and c["t1"] > 71.0
    assert any("trims" in r for r in json.loads(c["reasons"]))


def test_examples_for_the_ai_prompt(client, monkeypatch):
    import trimlearn
    import scoring
    import localai
    uid = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)["id"]
    pid = _proj(uid)
    a, r = clip(pid, text="chat thought bro was getting robbed"), clip(pid, text="okay so anyway welcome back to the stream")
    db.x("INSERT INTO feedback(user_id, clip_id, verdict, reason, transcript, subs, created) VALUES(?,?,?,?,?,?,?)",
         (uid, a, "approved", "", "chat thought bro was getting robbed", "{}", time.time()))
    db.x("INSERT INTO feedback(user_id, clip_id, verdict, reason, transcript, subs, created) VALUES(?,?,?,?,?,?,?)",
         (uid, r, "rejected", "Boring or too slow", "okay so anyway welcome back to the stream", "{}", time.time()))
    trimlearn._ex["at"] = 0
    seen = {}
    monkeypatch.setattr(localai, "ask", lambda host, model, prompt, **k: seen.setdefault("p", prompt) and {"hook": 50})
    scoring._judge("h", "m", "some transcript")
    p = seen["p"]
    assert "APPROVED" in p and "getting robbed" in p and "Boring or too slow" in p
    assert p.index("APPROVED") < p.index("Reply with JSON only") < p.index("TRANSCRIPT")


def _video(path, secs=100):
    import engine
    engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size=1280x720:rate=30:duration={secs}",
                "-f", "lavfi", "-i", f"sine=frequency=440:duration={secs}", "-c:v", "libx264", "-preset", "ultrafast",
                "-c:a", "aac", "-shortest", str(path)])


def test_wide_preview_is_built_served_and_tidied(client, monkeypatch):
    import footage
    import storage
    import wideview
    uid = me(client)
    pid = _proj(uid)
    src = Path(storage.DATA) / "cache" / "footage" / f"t{pid}" / "seg.mp4"
    src.parent.mkdir(parents=True, exist_ok=True)
    _video(src)
    monkeypatch.setattr(footage, "is_stream_first", lambda p: True)
    monkeypatch.setattr(footage, "have", lambda *a, **k: True)
    monkeypatch.setattr(footage, "ensure", lambda pid_, a, b, q="final", cancel=None: (src, 10.0))   # file starts 10 s in
    cid = clip(pid, t0=50.0, t1=75.0)
    w = wideview.build(cid)
    assert w and w["t0"] == 10.0 and 100.0 <= w["t1"] <= 110.5            # 5 s .. 120 s, cut to what the file holds
    f = Path(storage.DATA) / w["file"]
    import engine
    ww, hh, dur = engine.probe(f)
    assert hh == 360 and dur > 90
    r = client.get(f"/api/clips/{cid}/preview?before=45&after=45")
    assert r.status_code == 200 and r.json()["url"].startswith(f"/media/clipwide/{cid}") and r.json()["offset"] == 10.0
    assert client.get(r.json()["url"]).status_code == 200
    ctx = client.get(f"/api/clips/{cid}/context?before=45&after=45").json()
    assert ctx["wide"] and ctx["min_len"] >= 0
    # decided: the preview goes 15 minutes later, not before
    db.update("clips", cid, decision="approved", decided=time.time() - 60)
    assert wideview.tidy()[0] == 0 and f.exists()
    db.update("clips", cid, decided=time.time() - 16 * 60)
    assert wideview.tidy()[0] == 1 and not f.exists()
    assert db.get_clip(cid)["wide"] is None


def test_learning_endpoint_explains_trims(client):
    r = client.get("/api/learning")
    assert r.status_code == 200 and "trims" in r.json() and r.json()["trims"]["lines"]

def test_no_wide_preview_without_the_recording(client, monkeypatch, tmp_path):
    """A live cut is cleared after 2 hours. ClipForge used to try to read it again every 10 minutes for ever."""
    import footage
    import wideview
    pid = _proj(me(client))
    cid = clip(pid, t0=50.0, t1=75.0)
    cut = tmp_path / "49_4_500.mp4"
    db.update("projects", pid, source=str(cut), src_path=None)
    asked, tried, here = [], [], []
    monkeypatch.setattr(footage, "is_stream_first", lambda p: p["id"] == pid)
    monkeypatch.setattr(footage, "have", lambda pid_, a, b, q="final": q in here)
    monkeypatch.setattr(footage, "ensure", lambda *a, **k: tried.append(a) or 1 / 0)
    monkeypatch.setattr(wideview, "submit", asked.append)
    wideview.backfill()
    assert not asked and wideview.build(cid) is None and wideview.build(cid, force=True) is None and not tried
    here.append("preview")                        # the stretch itself is still on the Mac
    wideview.backfill()
    assert asked == [cid]
    here.clear()
    cut.write_bytes(b"x")                         # or the recording is
    wideview.backfill()
    assert asked == [cid, cid]
    for col in ("auto_posted", "let_go", "cleared"):       # posted or deleted: nobody will trim it
        db.update("clips", cid, **{col: time.time()})
        wideview.backfill()
        assert len(asked) == 2 and not wideview.wanted(db.get_clip(cid))
        db.update("clips", cid, **{col: None})


def test_a_wide_preview_that_fails_is_tried_less_and_less(client, monkeypatch):
    import footage
    import wideview
    pid = _proj(me(client))
    cid = clip(pid, t0=50.0, t1=75.0)
    db.update("projects", pid, source="https://example.com/v", src_path=None)
    asked = []
    monkeypatch.setattr(footage, "is_stream_first", lambda p: p["id"] == pid)
    monkeypatch.setattr(wideview, "submit", asked.append)
    monkeypatch.setattr(wideview, "_failed", {})
    t = time.time()
    wideview._note_failed(cid, t)
    assert wideview.backfill(t + 600) == 0 and wideview.backfill(t + 3601) == 1
    for _ in range(9):
        wideview._note_failed(cid, t)
    assert wideview.backfill(t + 23 * 3600) == 0 and wideview.backfill(t + 24 * 3600 + 1) == 1
