"""Notes Claude leaves on the Mac to add, change and remove campaigns (campaigninbox.py)."""
import json
import time

import pytest

import campaigninbox
import db

URL = "https://contentrewards.com/c/campaigns/9e1b1db7-348a-4818-897e-3baf9590a71e"


@pytest.fixture()
def box(client, tmp_path, monkeypatch):
    import alerts
    import pipeline
    me = db.q("SELECT id FROM users ORDER BY id DESC LIMIT 1", one=True)
    monkeypatch.setattr(campaigninbox, "owner", lambda: me)
    monkeypatch.setenv("CLIPFORGE_CAMPAIGN_INBOX", str(tmp_path / "box"))
    ran, told = [], []
    monkeypatch.setattr(pipeline, "submit", lambda fn, pid, **k: ran.append(pid))
    monkeypatch.setattr(alerts, "push", lambda uid, title, msg, **k: (told.append((title, msg)), (True, ""))[1])

    def leave(name, note):
        (tmp_path / "box").mkdir(exist_ok=True)
        (tmp_path / "box" / name).write_text(note if isinstance(note, str) else json.dumps(note))
        campaigninbox.sweep(wait=True)
        assert not (tmp_path / "box" / name).exists()
        return json.loads((tmp_path / "box" / "done" / name).read_text())
    leave.state = lambda: {c["id"]: c for c in json.loads((tmp_path / "box" / "state.json").read_text())["campaigns"]}
    leave.ran, leave.told, leave.uid, leave.dir = ran, told, me["id"], tmp_path / "box"
    return leave


def test_a_note_sets_up_a_campaign_with_creators_and_videos(client, box):
    note = {"action": "set", "url": URL, "name": "GTA 6 x Foltyn", "cpm": 1.5, "payout_type": "cpm", "joined": True,
            "hashtags": "#foltyn", "brief": "Only GTA 6 videos.", "creators": ["https://kick.com/foltyn", "not a channel!"],
            "videos": ["https://youtu.be/abcdefghijk", {"url": "https://drive.google.com/file/d/X/view", "from": "1:00", "to": "9:00"}],
            "alert": "Joined and set up"}
    r = box("1.json", note)
    assert r["ok"] and r["new"] and len(r["creators"]) == 1 and len(r["problems"]) == 1
    assert [v["started"] for v in r["videos"]] == [True, True] and len(box.ran) == 2
    assert box.told == [("GTA 6 x Foltyn", "Joined and set up")]
    c = next(c for c in client.get("/api/campaigns").json() if c["id"] == r["id"])
    assert c["joined"] and c["active"] and c["cpm"] == 1.5 and c["submit_url"] == URL
    assert [k["platform"] for k in c["creators"]] == ["kick"]
    opts = json.loads(db.get_project(r["videos"][1]["project_id"])["options"])
    assert (opts["range_start"], opts["range_end"], opts["campaign_video"]) == (60, 540, True)
    # the same note again changes nothing and clips nothing twice; a short note only changes what it says
    again = box("2.json", {k: v for k, v in note.items() if k != "alert"})
    assert again["id"] == r["id"] and not again["new"] and not any(v["started"] for v in again["videos"]) and len(box.ran) == 2
    box("3.json", {"action": "set", "url": URL + "?x=1", "hashtags": "#foltyn #gta6", "active": False})
    s = box.state()[r["id"]]
    assert s["hashtags"] == "#foltyn #gta6" and s["brief"] == "Only GTA 6 videos." and not s["active"] and len(s["videos"]) == 2


def test_a_creator_isnt_taken_from_a_running_campaign(client, box):
    a = box("a.json", {"action": "set", "url": URL, "name": "A", "creators": ["https://kick.com/shared"]})
    b = box("b.json", {"action": "set", "url": URL + "2", "name": "B", "creators": ["https://kick.com/shared"]})
    assert "already belongs" in b["problems"][0]["problem"]
    assert box.state()[a["id"]]["creators"] and not box.state()[b["id"]]["creators"]


def test_removing_keeps_the_records_and_never_reuses_the_number(client, box):
    a = box("a.json", {"action": "set", "url": URL, "name": "Old", "creators": ["https://kick.com/olds"],
                       "videos": ["https://youtu.be/oldoldold00"]})
    sub = db.x("INSERT INTO submissions(user_id, campaign_id, status, posted_at) VALUES(?,?,?,?)",
               (box.uid, a["id"], "posted", time.time()))
    assert "30 minutes" in box("r.json", {"action": "remove", "id": a["id"]})["problem"]
    db.update("submissions", sub, status="submitted")
    assert box("r.json", {"action": "remove", "url": URL, "pause_creators": True})["submissions_kept"] == 1
    kept = json.loads((box.dir / "removed" / f"campaign-{a['id']}.json").read_text())
    assert kept["campaign"]["name"] == "Old" and len(kept["submissions"]) == 1
    assert a["id"] not in box.state()
    assert db.q("SELECT status FROM creators WHERE id=?", (a["creators"][0]["id"],), one=True)["status"] == "paused"
    assert client.post("/api/campaigns", json={"name": "New"}).json()["id"] > a["id"]


def test_bad_notes_are_answered_not_followed(client, box):
    assert not box("x.json", "{half a no")["ok"]
    assert not box("y.json", {"action": "post", "url": URL})["ok"]
    assert not box("z.json", {"action": "set", "name": "No link"})["ok"]
    assert not box("w.json", {"action": "set", "url": URL, "name": "W", "end_date": "soon"})["ok"]
    assert box.state() == {}


def test_the_account_a_campaign_wants_tagged(client, box):
    import campaigns
    r = box("t.json", {"action": "set", "url": URL, "name": "T", "tag_youtube": "@FoltynGaming3", "tag_tiktok": "@klfoltyn"})
    c = box.state()[r["id"]]
    assert campaigns.tagged(c, "youtube", "He broke every rule 💀", 100) == "He broke every rule 💀 @FoltynGaming3"
    assert campaigns.tagged(c, "youtube", "@foltyngaming3 did it", 100) == "@foltyngaming3 did it"
    long = campaigns.tagged(c, "youtube", "word " * 25, 100)
    assert len(long) <= 100 and long.endswith("word @FoltynGaming3")
    assert campaigns.tagged(c, "tiktok", "Line one\nLine two", 300) == "Line one @klfoltyn\nLine two"
    assert campaigns.tagged({}, "youtube", "Same", 100) == campaigns.tagged(None, "youtube", "Same", 100) == "Same"
    assert not box("u.json", {"action": "set", "id": r["id"], "tag_youtube": "not a handle"})["ok"]
