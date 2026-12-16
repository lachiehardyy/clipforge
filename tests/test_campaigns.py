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


def test_posting_a_campaign_clip_tracks_it_for_one_tap_submit(client):
    """Content Rewards has no way for apps to submit: posting a campaign clip lines it up for "Submit to Content Rewards"
    (copy the post link, open the campaign's submit page), and you tick it off yourself."""
    r = client.post("/api/campaigns", json={"name": "TJR", "url": "https://whop.com/tjr/", "submit_url": "notalink"})
    assert r.status_code == 400
    camp = client.post("/api/campaigns", json={"name": "TJR", "url": "https://whop.com/tjr/",
                                               "submit_url": "https://whop.com/tjr/app/submit"}).json()
    assert camp["submit_url"] == "https://whop.com/tjr/app/submit"
    uid = me(client)
    cid = clip(project(uid, campaign_id=camp["id"]), judge_of(80, 80, 80, 80))
    other = clip(project(uid), judge_of(80, 80, 80, 80))
    # posted to YouTube by hand: tracked, timer running, submit page attached
    r = client.post(f"/api/clips/{cid}/manual-publish", json={"platform": "youtube", "url": "https://youtube.com/shorts/abc"}).json()
    assert len(r["to_submit"]) == 1
    s = r["to_submit"][0]
    assert s["platform"] == "youtube" and s["post_url"] == "https://youtube.com/shorts/abc" and s["status"] == "posted"
    assert s["submit_page"] == "https://whop.com/tjr/app/submit" and s["campaign"] == "TJR" and s["seconds_left"] > 1700
    # a clip without a campaign is not tracked
    assert client.post(f"/api/clips/{other}/manual-publish", json={"platform": "youtube"}).json()["to_submit"] == []
    # it waits on Post by hand with the button, until it's marked submitted
    items = {i["clip_id"]: i for i in client.get("/api/handpost").json()["items"]}
    assert items[cid]["to_submit"][0]["id"] == s["id"]
    # posting it to TikTok by hand too lines up a second submission (no link yet: the page asks for it)
    client.post(f"/api/handpost/{cid}", json={"platform": "tiktok", "action": "posted"})
    subs = client.get(f"/api/submissions?campaign_id={camp['id']}").json()
    assert sorted(x["platform"] for x in subs) == ["tiktok", "youtube"]
    assert all(x["submit_page"] == "https://whop.com/tjr/app/submit" for x in subs)
    # posting the same clip again doesn't make a duplicate
    client.post(f"/api/clips/{cid}/manual-publish", json={"platform": "youtube", "url": "https://youtube.com/shorts/abc"})
    assert len(client.get(f"/api/submissions?campaign_id={camp['id']}").json()) == 2
    for x in subs:
        client.patch(f"/api/submissions/{x['id']}", json={"status": "submitted", "post_url": "https://tiktok.com/@me/1"
                                                          if x["platform"] == "tiktok" else x["post_url"]})
    client.post(f"/api/handpost/{cid}", json={"platform": "instagram", "action": "skip"})
    assert cid not in {i["clip_id"] for i in client.get("/api/handpost").json()["items"]}
    # submitted stays submitted if it's posted again
    client.post(f"/api/clips/{cid}/manual-publish", json={"platform": "youtube"})
    assert {x["status"] for x in client.get(f"/api/submissions?campaign_id={camp['id']}").json()} == {"submitted"}


def test_track_for_campaign_row_is_reused_and_submit_page_falls_back(client):
    camp = client.post("/api/campaigns", json={"name": "NoSubmitPage", "url": "https://whop.com/x/"}).json()
    uid = me(client)
    cid = clip(project(uid, campaign_id=camp["id"]), judge_of(70, 70, 70, 70))
    planned = client.post(f"/api/campaigns/{camp['id']}/submissions", json={"clip_id": cid}).json()
    sid = campaigns.on_posted(uid, cid, "youtube", "https://youtube.com/shorts/z")
    assert sid == planned["id"]
    s = client.get(f"/api/submissions?campaign_id={camp['id']}").json()[0]
    assert s["status"] == "posted" and s["platform"] == "youtube" and s["submit_page"] == "https://whop.com/x/"


def test_auto_post_alert_opens_submit_page_and_copies_link(client, monkeypatch):
    import alerts
    camp = client.post("/api/campaigns", json={"name": "TJR", "submit_url": "https://whop.com/tjr/submit"}).json()
    uid = me(client)
    cid = clip(project(uid, campaign_id=camp["id"]), judge_of(80, 80, 80, 80))
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, message, created, mode) VALUES(?,?,?,?,?,?,?,?)",
               (cid, uid, "youtube", "done", "https://youtube.com/shorts/q", "Uploaded", time.time(), "auto"))
    campaigns.on_posted(uid, cid, "youtube", "https://youtube.com/shorts/q")
    sent = {}
    monkeypatch.setattr(alerts, "push", lambda *a, **k: sent.update(k, msg=a[2]))
    alerts.auto_post_result(jid)
    assert sent["click"] == "https://whop.com/tjr/submit" and sent["copy"] == "https://youtube.com/shorts/q"
    assert "Submit it to 'TJR'" in sent["msg"]


def test_bark_payload_carries_copy(monkeypatch):
    import alerts
    got = {}

    class R:
        status_code = 200
        text = "{}"

        def json(self):
            return {"code": 200}
    monkeypatch.setattr(alerts.requests, "post", lambda url, json=None, timeout=0: (got.update(json), R())[1])
    ok, _ = alerts._push_bark({"bark_key": "k"}, "t", "m", "https://whop.com/s", 3, True, "https://youtube.com/shorts/q")
    assert ok and got["url"] == "https://whop.com/s" and got["copy"] == "https://youtube.com/shorts/q" and got["autoCopy"] == "1"
