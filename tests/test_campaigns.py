"""Campaign briefs, match score, submissions with the submit-within timer, and earnings."""
import time

import campaigns
import crsubmit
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


def test_claude_is_asked_once_to_submit_fresh_content_rewards_posts(client):
    cr = client.post("/api/campaigns", json={"name": "CR", "submit_url": "https://contentrewards.com/c/campaigns/abc"}).json()
    other = client.post("/api/campaigns", json={"name": "Reach", "submit_url": "https://reachclipping.com/TJR"}).json()
    uid = me(client)
    mk = lambda camp, url: client.post(f"/api/campaigns/{camp['id']}/submissions",
                                       json={"clip_id": clip(project(uid), judge_of(80, 80, 80, 80)), "platform": "youtube",
                                             "post_url": url, "posted": True}).json()
    fresh, reach = mk(cr, "https://youtube.com/shorts/aaa"), mk(other, "https://youtube.com/shorts/bbb")
    sent = []
    send = lambda st, text: sent.append(text)
    assert crsubmit.auto_submit_sweep(send=send) == 0                  # not set up yet: nothing goes out
    assert client.get("/api/cr-autosubmit").json()["ready"] is False
    client.put("/api/settings", json={"cr_fire_url": "https://evil.example/v1/claude_code/routines/x/fire", "cr_fire_token": "sk-ant-oat01-t"})
    assert crsubmit.auto_submit_sweep(send=send) == 0                  # the token never goes anywhere but Anthropic
    client.put("/api/settings", json={"cr_fire_url": "https://api.anthropic.com/v1/claude_code/routines/trig_1/fire"})
    st = client.get("/api/cr-autosubmit").json()
    assert st["ready"] and st["token_set"] and client.get("/api/settings").json()["cr_fire_token"] == ""
    assert crsubmit.auto_submit_sweep(send=send) == 1
    assert crsubmit.auto_submit_sweep(send=send) == 0                  # once only
    assert len(sent) == 1 and "shorts/aaa" in sent[0] and "contentrewards.com/c/campaigns/abc" in sent[0]
    assert f'"submission_id": {fresh["id"]}' in sent[0] and "shorts/bbb" not in sent[0]
    assert "localhost" not in sent[0] and "only contentrewards.com" in sent[0]
    # too old to submit (past the window): left alone
    late = mk(cr, "https://youtube.com/shorts/ccc")
    db.update("submissions", late["id"], posted_at=time.time() - 40 * 60)
    assert crsubmit.auto_submit_sweep(send=send) == 0
    # switched off: nothing
    client.put("/api/settings", json={"cr_auto_submit": "off"})
    mk(cr, "https://youtube.com/shorts/ddd")
    assert crsubmit.auto_submit_sweep(send=send) == 0
    assert reach["status"] == "posted"


def test_content_rewards_address_check():
    assert crsubmit.is_content_rewards("https://contentrewards.com/c/campaigns/x")
    assert crsubmit.is_content_rewards("https://www.contentrewards.com/")
    assert not crsubmit.is_content_rewards("https://contentrewards.com.evil.io/x")
    assert not crsubmit.is_content_rewards("https://reachclipping.com/TJR")


def test_claudes_clip_submitted_notes_mark_submissions(client, tmp_path, monkeypatch):
    import json
    import alerts
    monkeypatch.setenv("CLIPFORGE_CR_INBOX", str(tmp_path / "box"))
    told = []
    monkeypatch.setattr(alerts, "submitted", lambda sid: told.append(sid))
    cr = client.post("/api/campaigns", json={"name": "CR", "submit_url": "https://contentrewards.com/c/campaigns/abc"}).json()
    uid = me(client)
    mk = lambda url: client.post(f"/api/campaigns/{cr['id']}/submissions",
                                 json={"clip_id": clip(project(uid), judge_of(80, 80, 80, 80)), "platform": "youtube",
                                       "post_url": url, "posted": True}).json()
    yt, tt, other = (mk("https://youtube.com/shorts/resLyIkRn60"), mk("https://tiktok.com/@vyralix09/video/7722259838968892692"),
                     mk("https://youtube.com/shorts/zzzzzzzz"))
    assert crsubmit.inbox_sweep() == 0                                 # no folder yet: nothing happens
    box = tmp_path / "box"
    box.mkdir()
    note = lambda name, d: (box / name).write_text(json.dumps(d))
    note("a.json", {"submission_id": yt["id"], "post_url": "https://www.youtube.com/watch?v=resLyIkRn60"})
    note("b.json", {"submission_id": tt["id"], "post_url": "https://www.tiktok.com/@vyralix09/video/7722259838968892692?x=1"})
    note("c.json", {"submission_id": other["id"], "post_url": "https://youtube.com/shorts/resLyIkRn60"})   # wrong clip
    note("d.json", "not a note")
    assert crsubmit.inbox_sweep() == 2
    rows = {r["id"]: r for r in db.q("SELECT * FROM submissions")}
    assert rows[yt["id"]]["status"] == rows[tt["id"]]["status"] == "submitted" and rows[yt["id"]]["submitted_at"]
    assert rows[other["id"]]["status"] == "posted" and sorted(told) == sorted([yt["id"], tt["id"]])
    assert not list(box.glob("*.json")) and sorted(p.name for p in (box / "not matched").iterdir()) == ["c.json", "d.json"]
    note("e.json", {"submission_id": yt["id"], "post_url": "https://youtu.be/resLyIkRn60"})        # already done: no 2nd alert
    assert crsubmit.inbox_sweep() == 0 and len(told) == 2 and not (box / "e.json").exists()


def test_a_send_that_did_not_get_through_is_tried_again(client):
    cr = client.post("/api/campaigns", json={"name": "CR", "submit_url": "https://contentrewards.com/c/campaigns/abc"}).json()
    uid = me(client)
    client.put("/api/settings", json={"cr_fire_url": "https://api.anthropic.com/v1/claude_code/routines/trig_1/fire",
                                      "cr_fire_token": "sk-ant-oat01-t"})
    sub = client.post(f"/api/campaigns/{cr['id']}/submissions",
                      json={"clip_id": clip(project(uid), judge_of(80, 80, 80, 80)), "platform": "tiktok",
                            "post_url": "https://tiktok.com/@vyralix09/video/1", "posted": True}).json()
    tries = []
    assert crsubmit.auto_submit_sweep(send=lambda st, t: (tries.append(t), (False, "Couldn't reach Claude"))[1]) == 1
    assert db.q("SELECT auto_asked FROM submissions WHERE id=?", (sub["id"],), one=True)["auto_asked"] is None          # not marked: next minute tries again
    assert crsubmit.auto_submit_sweep(send=lambda st, t: tries.append(t)) == 1
    assert db.q("SELECT auto_asked FROM submissions WHERE id=?", (sub["id"],), one=True)["auto_asked"]
    assert crsubmit.auto_submit_sweep(send=lambda st, t: tries.append(t)) == 0
    assert len(tries) == 2


def test_content_rewards_still_goes_out_while_the_review_queue_redo_holds_the_monitor(monkeypatch):
    import monitor
    import pipeline
    ran = []
    monkeypatch.setattr(crsubmit, "auto_submit_sweep", lambda *a, **k: ran.append("ask"))
    monkeypatch.setattr(crsubmit, "inbox_sweep", lambda *a, **k: ran.append("notes"))
    monkeypatch.setattr(campaigns, "reminder_sweep", lambda *a, **k: ran.append("remind"))
    pipeline.REDO_HOLD.set()
    try:
        monitor.tick()
    finally:
        pipeline.REDO_HOLD.clear()
    assert ran == ["remind", "ask", "notes"]
