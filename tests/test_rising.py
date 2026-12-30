"""Trending streamers: who counts as growing, who is left out, and how they are added and dropped. No network."""
import time

import pytest

import autopost
import db
import helpers
import monitor
import rising
import scout

DAY = 86400


@pytest.fixture()
def uid(client, monkeypatch):
    u = helpers.me(client)
    monkeypatch.setattr(rising, "sources", lambda user_id, st: {"kick": True, "twitch": False, "youtube": False})
    return u


def live(name, viewers, **k):
    return {"platform": "kick", "ext_id": "id-" + name, "handle": name, "name": name, "viewers": viewers, "title": "chatting",
            "category": "Just Chatting", "started": None, **k}


def history(uid, now, days, viewers_on):
    """One look a day for `days` days up to today. viewers_on(days_ago) -> streams that day."""
    for ago in range(days - 1, -1, -1):
        rising.record(uid, "kick", viewers_on(ago), now - ago * DAY)


def grown(ago):
    return [live("steady", 20000), live("newstar", 15000 if ago < 7 else 3000), live("small", 900)]


def run(uid, now, streams, monkeypatch):
    monkeypatch.setitem(rising.TOP, "kick", lambda u, st: streams)
    db.set_setting(uid, "rising_at_kick", "0")
    rising.round_for(uid, now)


def creators(uid):
    return {c["handle"]: c for c in db.q("SELECT * FROM creators WHERE user_id=?", (uid,))}


def test_adds_the_one_who_is_growing(uid, monkeypatch):
    now = time.time()
    history(uid, now - DAY, 27, grown)
    run(uid, now, grown(0), monkeypatch)
    got = creators(uid)
    assert list(got) == ["newstar"]                      # not the steady giant, not the small one
    c = got["newstar"]
    assert c["found_by"] == "rising" and c["status"] == "active" and c["platform"] == "kick" and c["auto"] == 1
    st = rising.state(uid)
    assert [r["name"] for r in st["following"]] == ["newstar"] and "15K viewers, up from 3.0K" in st["following"][0]["why"]


def test_nothing_is_picked_before_there_is_history(uid, monkeypatch):
    now = time.time()
    history(uid, now - DAY, 4, grown)
    run(uid, now, grown(0), monkeypatch)
    assert not creators(uid)


def test_one_viral_night_is_not_a_trend(uid, monkeypatch):
    now = time.time()
    spike = lambda ago: [live("steady", 20000), live("oneoff", 60000 if ago == 0 else 3000)]
    history(uid, now - DAY, 27, lambda ago: spike(1))
    run(uid, now, spike(0), monkeypatch)
    assert not creators(uid)


def test_new_to_the_list(uid):
    now = time.time()
    history(uid, now, 28, lambda ago: [live("steady", 3000)] + ([live("fresh", 9000)] if ago < 6 else []))
    m = rising.from_samples(uid, "kick", "id-fresh", now)
    assert m["growth"] == 3 and "new to Kick" in m["why"]


@pytest.mark.parametrize("bad", [
    {"category": "Slots & Casino"}, {"mature": True}, {"title": "24/7 best moments"}, {"title": "RERUN: yesterday"},
    {"name": "ESL Esports"}, {"category": "Sports"}, {"platform": "youtube", "started": time.time() - 40 * 3600},
    {"name": "PROPHET SOMEONE"}, {"name": "Rain Sound Natural"}, {"name": "Lili Rainbow ASMR"}, {"name": "eplcs_en"}, {"title": "Sunday worship live"}])
def test_unsuitable_streams_are_left_out(bad):
    assert rising.suitable({**live("x", 9000), **bad})


def test_ordinary_streams_are_fine():
    for cat in ("Just Chatting", "IRL", "Grand Theft Auto V", "Fortnite", "VALORANT"):
        assert rising.suitable(live("xqc", 9000, category=cat, started=time.time() - 3600)) is None


def test_someone_you_already_follow_elsewhere_is_not_added_twice(uid, monkeypatch):
    db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, created) VALUES(?,?,?,?,?,'active',0)",
         (uid, "newstar - All Videos sorted by Date", "twitch", "newstar_", "https://www.twitch.tv/newstar_"))
    now = time.time()
    history(uid, now - DAY, 27, grown)
    run(uid, now, grown(0), monkeypatch)
    assert list(creators(uid)) == ["newstar_"]


def test_removed_creator_never_comes_back(client, uid, monkeypatch):
    now = time.time()
    history(uid, now - DAY, 27, grown)
    run(uid, now, grown(0), monkeypatch)
    assert client.delete(f"/api/creators/{creators(uid)['newstar']['id']}").status_code == 200
    db.set_setting(uid, "rising_added_at", "0")
    run(uid, now + 2 * DAY, grown(0), monkeypatch)
    assert not creators(uid)


def test_limits(uid, monkeypatch):
    now = time.time()
    two = lambda ago: grown(ago) + [live("second", 14000 if ago < 7 else 3000)]
    history(uid, now - DAY, 27, two)
    for _ in range(rising.BUSY):
        db.x("INSERT INTO projects(user_id, title, source, kind, status, created) VALUES(?,?,?,?,?,?)", (uid, "t", "s", "url", "queued", now))
    run(uid, now, two(0), monkeypatch)
    assert not creators(uid) and "catches up" in rising.state(uid)["blocked"]        # the Mac is behind
    db.x("UPDATE projects SET status='done' WHERE user_id=?", (uid,))
    run(uid, now, two(0), monkeypatch)
    run(uid, now + 3600, two(0), monkeypatch)
    assert list(creators(uid)) == ["newstar"]                                        # one a day
    db.set_setting(uid, "rising_max", "1")
    run(uid, now + DAY, two(0), monkeypatch)
    assert list(creators(uid)) == ["newstar"]                                        # and never more than the most allowed


def test_dropped_when_they_cool_down_unless_kept(uid, monkeypatch):
    now = time.time()
    history(uid, now - DAY, 27, grown)
    run(uid, now, grown(0), monkeypatch)
    cold = [live("steady", 20000), live("newstar", 2500)]
    for d in range(1, 17):
        run(uid, now + d * DAY, cold, monkeypatch)
    c = creators(uid)["newstar"]
    assert c["status"] == "paused"
    assert "viewers from" in rising.state(uid)["dropped"][0]["ended_why"]


def test_switched_off_does_nothing(uid, monkeypatch):
    db.set_setting(uid, "rising_on", "0")
    monkeypatch.setitem(rising.TOP, "kick", lambda u, st: pytest.fail("looked while switched off"))
    rising.round_for(uid)


def test_a_failed_look_is_shown_not_hidden(uid, monkeypatch):
    def boom(u, st):
        raise scout.ScoutError("HTTP 401")
    monkeypatch.setitem(rising.TOP, "kick", boom)
    rising.round_for(uid)
    assert next(s for s in rising.state(uid)["sources"] if s["platform"] == "kick")["error"] == "HTTP 401"


def test_posting_switch(client, uid):
    """With posting off, a trending creator's clip waits for you; approving it or a campaign lets it go."""
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, created, found_by) "
               "VALUES(?,'n','kick','n','u','active',0,'rising')", (uid,))
    clip = db.get_clip(helpers.clip(helpers.project(uid, creator_id=cid)))
    assert not rising.held(clip)                                   # Lachie's choice: they post
    assert client.put("/api/settings", json={"rising_post": "0"}).status_code == 200
    assert rising.held(clip) and autopost.post(uid, clip, autopost.settings(uid)) is None
    assert not rising.held({**clip, "decision": "approved"})
    db.update("creators", cid, campaign_id=5)
    assert not rising.held(clip)
    db.update("creators", cid, campaign_id=None, found_by=None)
    assert not rising.held(clip)                                   # your own creators are never held


def test_buttons(client, uid):
    rid = db.x("INSERT INTO rising(user_id, platform, ext_id, handle, name, status, checked, growth, days, score, viewers, why) "
               "VALUES(?,'twitch','9','abc','Abc','watching',?,3,5,80,9000,'why')", (uid, time.time()))
    assert [r["name"] for r in client.get("/api/rising").json()["candidates"]] == ["Abc"]
    s = client.post(f"/api/rising/{rid}/add").json()
    assert s["following"][0]["name"] == "Abc" and not s["candidates"]
    assert client.post(f"/api/rising/{rid}/add").status_code == 400
    assert client.post(f"/api/rising/{rid}/keep").json()["following"] == []
    db.x("INSERT INTO rising(user_id, platform, ext_id, handle, name, status, checked, growth, days, score) "
         "VALUES(?,'kick','10','abclive','AbcLive','watching',?,3,5,80)", (uid, time.time()))
    assert client.post(f"/api/rising/{rid}/dismiss").json()["candidates"] == []      # nor on another platform
    assert creators(uid)["abc"]["status"] == "paused"


# ---------------------------------------------------------------- the platforms' own data, with the calls mocked

def test_kick_list(monkeypatch):
    seen = {}
    monkeypatch.setattr(scout, "_kick_headers", lambda st: {})
    monkeypatch.setattr(rising, "_get", lambda url, p, h: seen.update(url=url, **p) or {"data": [
        {"broadcaster_user_id": 7, "slug": "abc", "viewer_count": 5000, "stream_title": "hi", "category": {"id": 1, "name": "IRL"},
         "has_mature_content": False, "started_at": "2026-12-22T01:00:00Z"}]})
    s = rising.top_kick(1, {})[0]
    assert (s["handle"], s["viewers"], s["category"], s["mature"]) == ("abc", 5000, "IRL", False) and s["started"]
    assert seen["url"].endswith("/livestreams") and seen["sort"] == "viewer_count" and seen["language"] == "en"


def test_twitch_growth_from_clips(monkeypatch):
    now = time.time()
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    monkeypatch.setattr(monitor, "_twitch_headers", lambda st: {})

    def get(url, p, h):
        if url.endswith("/clips"):
            return {"data": [{"view_count": 60000 if p["ended_at"] == iso(now) else 5000}] * 2}
        return {"data": [{"created_at": iso(now - d * DAY)} for d in range(10)]}
    monkeypatch.setattr(rising, "_get", get)
    m = rising.from_twitch("1", 8000, {}, now)
    assert m["growth"] == 12 and m["days"] >= 6 and rising.score(m) >= rising.BAR
    monkeypatch.setattr(rising, "_get", lambda url, p, h: {"data": [{"view_count": 11000 if p.get("ended_at") == iso(now) else 1900}]})
    with pytest.raises(rising.Unfit, match="only got 11K views"):       # like the second real pick: 5x growth, but tiny
        rising.from_twitch("1", 2000, {}, now)


def test_youtube_growth_from_recent_streams(monkeypatch):
    now = time.time()
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    hours, title, views, lang, country = 3, "stream {}", 400000, None, "US"
    ages = [2, 4, 6, 9, 20, 25, 30, 40]
    monkeypatch.setattr(scout, "_yt_auth", lambda u, st: ({}, {}))

    def get(path, p, auth):
        if path == "channels":
            return {"items": [{"snippet": {"title": "Abc", "customUrl": "@abc", "country": country}, "contentDetails": {"relatedPlaylists": {"uploads": "U"}}}]}
        if path == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": str(a)}} for a in ages]}
        return {"items": [{"snippet": {"publishedAt": iso(now - a * DAY), "title": title.format(a), "defaultAudioLanguage": lang}, "contentDetails": {"duration": f"PT{hours}H"},
                           "statistics": {"viewCount": str(views) if a <= 14 else "100000"}} for a in ages]
                + [{"snippet": {"publishedAt": iso(now - 3 * DAY)}, "contentDetails": {"duration": "PT40S"}, "statistics": {"viewCount": "9000000"}}]}
    monkeypatch.setattr(scout, "_yt_get", get)
    monkeypatch.setattr(rising, "_seen", lambda *a: [9000])
    with pytest.raises(rising.Unfit, match="one day only"):
        rising.from_youtube(1, "UC1", 9000, {}, now)
    monkeypatch.setattr(rising, "_seen", lambda *a: [9000, 9000])
    m = rising.from_youtube(1, "UC1", 9000, {}, now)
    assert m["growth"] == 4 and m["days"] == 4 and m["handle"] == "@abc"          # the Short doesn't count
    views = 1700000
    with pytest.raises(rising.Unfit, match="doesn't look real"):
        rising.from_youtube(1, "UC1", 9000, {}, now)
    views = 400000
    for country in ("VN", None):                                                  # not saying where from isn't enough either
        with pytest.raises(rising.Unfit, match="English"):
            rising.from_youtube(1, "UC1", 9000, {}, now)
    lang = "en-US"
    assert rising.from_youtube(1, "UC1", 9000, {}, now)["growth"] == 4            # abroad, but says it's in English
    lang, country = "vi", "US"
    with pytest.raises(rising.Unfit, match="English"):
        rising.from_youtube(1, "UC1", 9000, {}, now)
    lang, views = None, 17000
    with pytest.raises(rising.Unfit, match="only get about 17K views"):
        rising.from_youtube(1, "UC1", 9000, {}, now)
    # like the first real pick: 12-hour streams every day under one title
    views, hours, title, ages = 400000, 12, "ROBBING BANKS", list(range(2, 15)) + [20, 25, 30]
    with pytest.raises(rising.Unfit, match="around the clock"):
        rising.from_youtube(1, "UC1", 9000, {}, now)
    hours = 3
    with pytest.raises(rising.Unfit, match="same title"):
        rising.from_youtube(1, "UC1", 9000, {}, now)


def test_score_needs_growth_and_reach():
    big_flat = {"growth": 1.0, "viewers": 50000, "days": 7}
    small_fast = {"growth": 4, "viewers": 1000, "days": 3}
    star = {"growth": 3, "viewers": 10000, "days": 5}
    assert rising.score(big_flat) < rising.BAR and rising.score(small_fast) < rising.BAR and rising.score(star) >= 70


def test_first_real_numbers():
    """What ClipForge measured on 2026-12-22: small channels having a good week aren't enough."""
    for growth, viewers, days in ((3.46, 2016, 7), (2.3, 4862, 12), (2.53, 4028, 3), (1.93, 4219, 6)):
        assert rising.score({"growth": growth, "viewers": viewers, "days": days}) < rising.BAR
    assert rising.score({"growth": 2.5, "viewers": 12000, "days": 5}) >= rising.BAR


def test_only_new_streams_of_a_pick_are_clipped(uid):
    now = time.time()
    mk = lambda by: db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, created, found_by) "
                         "VALUES(?,'n','kick','n','u','active',?,?)", (uid, now, by))
    st = {"clip_since": ""}
    pick, yours = mk("rising"), mk(None)
    assert monitor.too_old({"creator_id": pick, "started": now - 3 * DAY}, st)
    assert not monitor.too_old({"creator_id": pick, "started": now - 3600}, st)
    assert not monitor.too_old({"creator_id": yours, "started": now - 3 * DAY}, st)


def test_stricter_rules_drop_an_earlier_bad_pick(uid, monkeypatch):
    now = time.time()
    rid = db.x("INSERT INTO rising(user_id, platform, ext_id, handle, name, status, checked, growth, days, score, viewers, why) "
               "VALUES(?,'youtube','UC9','@loop','Loop','watching',?,3,12,60,4800,'why')", (uid, now))
    rising.add(uid, db.q("SELECT * FROM rising WHERE id=?", (rid,), one=True), now)

    def unfit(*a):
        raise rising.Unfit("streams nearly around the clock")
    monkeypatch.setattr(rising, "from_youtube", unfit)
    run(uid, now, [live("steady", 20000)], monkeypatch)
    assert creators(uid)["@loop"]["status"] == "paused"
    assert db.q("SELECT status FROM rising WHERE id=?", (rid,), one=True)["status"] == "dropped"


def _follow(uid, now, name="Quiet"):
    rid = db.x("INSERT INTO rising(user_id, platform, ext_id, handle, name, status, checked, growth, days, score, viewers, why) "
               "VALUES(?,'youtube',?,?,?,'watching',?,3,5,80,12000,'why')", (uid, "UC" + name, "@" + name.lower(), name, now))
    rising.add(uid, db.q("SELECT * FROM rising WHERE id=?", (rid,), one=True), now)
    return db.q("SELECT * FROM rising WHERE id=?", (rid,), one=True)


def _project(uid, r, now, status, error=None):
    return db.x("INSERT INTO projects(user_id, title, status, error, created, creator_id, creator_name) VALUES(?,'t',?,?,?,?,?)",
                (uid, status, error, now, r["creator_id"], r["name"]))


def test_a_pick_without_speech_is_dropped(uid):
    now = time.time()
    r = _follow(uid, now)
    silent = "Not enough speech was found in this video to make clips."
    _project(uid, r, now - 60, "done")                                            # from before: not theirs
    for _ in range(2):
        _project(uid, r, now + 60, "error", silent)
    assert rising.cooled(uid, r, now + 90) is None
    _project(uid, r, now + 60, "error", silent)
    assert "speech" in rising.cooled(uid, r, now + 90)
    _project(uid, r, now + 60, "done")
    assert rising.cooled(uid, r, now + 90) is None


def test_the_next_creator_does_not_inherit_a_removed_ones_clips(client, uid):
    import schema
    now = time.time()
    r = _follow(uid, now, "First")
    p = _project(uid, r, now, "done")
    owner = lambda pid: db.q("SELECT creator_id FROM projects WHERE id=?", (pid,), one=True)["creator_id"]
    assert client.delete(f"/api/creators/{r['creator_id']}").status_code == 200
    assert owner(p) is None
    n = _follow(uid, now, "Second")
    old, own = _project(uid, {**n, "name": "First"}, now - DAY, "done"), _project(uid, n, now + 60, "done")   # mixed up before the fix
    schema._m44_removed_creators()
    assert owner(old) is None and owner(own) == n["creator_id"]
