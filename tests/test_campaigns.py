"""Campaign briefs, match score, submissions with the submit-within timer, and earnings."""
import time

import campaigns
import db
from helpers import clip, judge_of, me, project

BRIEF = """Clip the best moments from the streams.
Pays $1.50 per 1000 views. Budget: $5k
Clips must be 15-45 seconds.
Post on TikTok or Instagram only.
Include #ad and #streamclips in the caption.
Tag @bigstreamer in the caption.
Submit within 30 minutes of posting.
Don't add a watermark.
Do not use music."""


def test_brief_analysis_reads_only_what_is_there():
    a = campaigns.analyse_brief(BRIEF)
    f = a["found"]
    assert f["cpm"] == 1.5 and f["payout_type"] == "cpm" and f["budget"] == 5000
    assert f["min_len"] == 15 and f["max_len"] == 45
    assert f["platforms"] == ["tiktok", "instagram"]
    assert f["hashtags"] == ["#ad", "#streamclips"] and f["attribution"] == "@bigstreamer"
    assert f["submit_minutes"] == 30 and f["watermark_required"] is False
    assert all(k in a["evidence"] for k in f)
    assert any("music" in d.lower() for d in a["donts"])
    assert campaigns.analyse_brief("Just make cool clips please.")["found"] == {}


def test_campaign_fields_and_match(client):
    r = client.post("/api/campaigns", json={"name": "Big", "min_len": 15, "max_len": 45, "hashtags": "#ad", "payout_type": "cpm",
                                            "cpm": 1.5, "brief": "clips about ranked games and clutch plays", "restrictions": "no gambling"})
    assert r.status_code == 200, r.text
    camp = r.json()
    assert camp["money"]["text"] == "USD 1.5 per 1,000 views" and camp["joined"] == 0
    uid = me(client)
    good = clip(project(uid), judge_of(80, 80, 80, 80), text="that ranked clutch was insane", t0=0, t1=30, cap={"tags": ["ad"]})
    bad = clip(project(uid), judge_of(30, 30, 30, 30), text="lets talk about gambling odds", t0=0, t1=90)
    ms = {m["clip_id"]: m["match"] for m in client.get(f"/api/campaigns/{camp['id']}/matches").json()}
    assert ms[good]["score"] > ms[bad]["score"] and ms[good]["score"] >= 80
    assert any(i["label"] == "Avoids restricted content" and i["got"] == 0 for i in ms[bad]["items"])


def test_submission_timer_and_reminders(client):
    camp = client.post("/api/campaigns", json={"name": "Timer", "payout_type": "cpm", "cpm": 2}).json()
    uid = me(client)
    cid = clip(project(uid), judge_of(70, 70, 70, 70))
    s = client.post(f"/api/campaigns/{camp['id']}/submissions", json={"clip_id": cid, "platform": "tiktok", "posted": True}).json()
    assert s["status"] == "posted" and 1790 <= s["seconds_left"] <= 1800
    assert client.post(f"/api/campaigns/{camp['id']}/submissions", json={"clip_id": cid, "platform": "tiktok"}).status_code == 409
    sent = []
    note = lambda u, text, link="": sent.append(text)
    row = db.q("SELECT * FROM submissions WHERE id=?", (s["id"],), one=True)
    campaigns.reminder_sweep(note, now=row["submit_by"] - 500)
    campaigns.reminder_sweep(note, now=row["submit_by"] - 400)          # only once
    campaigns.reminder_sweep(note, now=row["submit_by"] + 5)
    assert len(sent) == 2 and "within" in sent[0] and "closed" in sent[1]
    r = client.patch(f"/api/submissions/{s['id']}", json={"status": "submitted", "views": 10000}).json()
    assert r["status"] == "submitted" and r["estimated_earnings"] == 20.0
    client.patch(f"/api/submissions/{s['id']}", json={"status": "paid", "earnings": 18.5})
    e = {x["name"]: x for x in client.get("/api/earnings").json()}["Timer"]
    assert e["recorded"] == 18.5 and e["paid"] == 1


def test_joining_is_only_recorded_never_done():
    import inspect
    src = inspect.getsource(campaigns)
    assert "requests" not in src and "urllib" not in src          # no network calls to any campaign site
