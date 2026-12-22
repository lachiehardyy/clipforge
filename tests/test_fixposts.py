"""The two posts with wrong words are corrected, made again and reposted in place of the old ones, once."""
import json
import re

import captions
import db
import fixposts
import pipeline
from helpers import clip
from test_postplan import _setup


def _posted(uid, cid, video, words, t0, t1):
    c = db.get_clip(cid)
    d = pipeline.project_dir(c["project_id"])
    d.mkdir(parents=True, exist_ok=True)
    (d / "transcript.json").write_text(json.dumps([{"w": w, "s": s, "e": s + 0.2} for w, s in words]))
    db.update("clips", cid, t0=t0, t1=t1, version=2, cap=json.dumps({"tags": ["#fyp"], "title": "Old", "post_title": "Old her"}),
              cards=json.dumps([{"text": "Old", "start": 0.3, "end": 4.0}]))
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, created, mode) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", "https://youtube.com/shorts/" + video, 1.0, "top"))
    return d / "transcript.json"


def test_both_posts_are_corrected_and_made_again_once(client, monkeypatch):
    uid, (a, b0) = _setup(client, n=2)
    b = clip(db.get_clip(b0)["project_id"])
    made = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, c, **k: made.append(c))
    ta = _posted(uid, a, "dde4hW4FVd8", [("before", 1700.0), ("I", 1746.2), ("told", 1746.9), ("after", 1790.0)], 1741.37, 1779.01)
    assert fixposts.sweep() == [a] and made == [a]
    got = [w["w"] for w in json.loads(ta.read_text())]
    assert got[0] == "before" and got[-1] == "after" and "Jamal," in got and "told" not in got
    c = db.get_clip(a)
    assert "So, Jamal, how do you feel" in c["transcript"] and "Jamal" in c["title"]
    assert json.loads(c["cards"])[0] == {"text": c["title"], "start": 0.3, "end": 4.0}
    assert json.loads(c["cap"])["tags"] == ["#fyp"] and c["auto_keep"] == 1 and c["mine"] == 1
    db.update("clips", a, status="ready", version=3)
    tb = _posted(uid, b, "H3UcCmMBgEc", [("night", 7600.0), ("the", 7715.0), ("night.", 7715.3), ("Night", 7800.0)], 7708.54, 7746.33)
    assert fixposts.sweep() == [b]
    assert [w["w"] for w in json.loads(tb.read_text())] == ["night", "the", "knight.", "Night"]
    cap = json.loads(db.get_clip(b)["cap"])
    assert "Him The Knight" in cap["post_title"] and not re.search(r"\b(her|night)\b", json.dumps(cap).lower())
    db.update("clips", b, status="ready", version=3)
    assert fixposts.sweep() == [] and made == [a, b]             # only once
    rows = db.q("SELECT * FROM scheduled_posts WHERE clip_id IN (?,?) AND status='waiting'", (a, b))
    assert len(rows) == 2 and all(r["replaces_url"] and r["min_version"] == 3 for r in rows)
    db.x("DELETE FROM publishes WHERE clip_id IN (?,?)", (a, b))
    assert fixposts.sweep() == []                                # a ClipForge that never posted them: nothing happens


def test_the_new_hooks_pass_our_own_check():
    for fix in fixposts.FIXES:
        text = " ".join(w for w, *_ in fix.get("words") or []) or "Clix, are you an idiot? Why would you give me the knight?"
        for line in (fix["hook"], fix["caption"], fix["post_title"]):
            line = re.sub(r"[A-Z]\w+", lambda m: m[0] if m[0] in ("Lacy", "Clix", "Speed", "Jamal", "Japan") else m[0].lower(), line)
            assert captions._hook_problem(line, text, "Lacy Clix Speed Jamal Japan") == ""
    ws = fixposts.FIXES[0]["words"]
    assert all(x[1] <= y[1] and x[2] > x[1] for x, y in zip(ws, ws[1:]))


def test_a_repost_that_got_another_hook_gets_the_corrected_one_back(client, monkeypatch):
    uid, (a,) = _setup(client, n=1)
    made = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, c, **k: made.append(c))
    _posted(uid, a, "dde4hW4FVd8", [("before", 1700.0), ("told", 1746.9)], 1741.37, 1779.01)
    assert fixposts.sweep() == [a]
    fix, right = fixposts.FIXES[0], db.get_clip(a)["title"]
    db.update("clips", a, status="ready", version=4, title=fix["rewritten"])
    assert fixposts.sweep() == [a] and made == [a, a] and db.get_clip(a)["title"] == right
    rows = db.q("SELECT * FROM scheduled_posts WHERE clip_id=? ORDER BY id", (a,))
    assert [r["status"] for r in rows] == ["cancelled", "waiting"] and rows[1]["min_version"] == 5
    db.update("clips", a, status="ready", version=5)
    assert fixposts.sweep() == []
    db.update("clips", a, title="A hook you typed")
    assert fixposts.sweep() == []                                # your own change stays
    db.update("clips", a, title=fix["rewritten"])
    db.x("UPDATE scheduled_posts SET status='posted' WHERE clip_id=?", (a,))
    assert fixposts.sweep() == []                                # already up: never again
    db.x("DELETE FROM publishes WHERE clip_id=?", (a,))


def test_new_ways_of_writing_hooks_leave_your_own_hooks_alone(client, monkeypatch):
    uid, (a, b) = _setup(client, n=2)
    db.x("UPDATE clips SET decision=NULL WHERE id IN (?,?)", (a, b))
    db.update("clips", a, mine=1, title="Mine")
    seen = []
    monkeypatch.setattr(pipeline, "clip_hook_and_caption", lambda text, title, *x, **k: seen.append(title) or {
        "title": "New", "main": "new", "writer": "ai", "tags": []})
    monkeypatch.setattr(pipeline, "_redo_submit", lambda cid: None)
    first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)["id"]
    old = db.get_settings(first).get("hooks_version")
    db.set_setting(first, "hooks_version", "0")
    pipeline.refresh_review_hooks()
    db.set_setting(first, "hooks_version", old or "")
    assert db.get_clip(a)["title"] == "Mine" and "Mine" not in seen and db.get_clip(b)["title"] == "New"


def test_the_speed_repost_no_longer_asks_youtube(monkeypatch):
    import postplan
    import publish

    def no(*a):
        raise AssertionError("YouTube was asked")
    monkeypatch.setattr(publish, "fresh_token", no)
    r = {"id": 0, "replaces_url": "https://youtube.com/shorts/dde4hW4FVd8", "min_version": 5, "gone_checked": 100.0,
         "message": postplan.WAIT_DELETE}
    assert postplan._redo_blocker(r, {"status": "ready", "version": 5}, 1, {}, 200.0) is None
    assert postplan._redo_blocker(r, {"status": "ready", "version": 4}, 1, {}, 200.0) == "Making the fixed version…"
    other = {**r, "replaces_url": "https://youtube.com/shorts/H3UcCmMBgEc"}
    assert postplan._redo_blocker(other, {"status": "ready", "version": 5}, 1, {}, 200.0) == postplan.WAIT_DELETE
