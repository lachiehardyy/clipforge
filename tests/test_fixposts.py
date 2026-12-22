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
