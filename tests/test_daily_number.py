"""One number ("Videos to post a day") covers everything ClipForge posts by itself."""
import time

import pytest

import autopost
import db
import postplan
import posttimes
import publishing
import schema
from helpers import clip, me, project
from test_posttimes import _on, at, launched  # noqa: F401

NOW = (23, 14, 5)            # a Wednesday, in a posting time


def _posted(uid, n, mode, when, status="done", platforms=("youtube",)):
    for _ in range(n):
        c = clip(project(uid), decision="rejected")
        for p in platforms:
            db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
                 (c, uid, p, status, when, mode))


def _schedule(uid, t, manual=0):
    cid = clip(project(uid), decision="approved")
    db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, manual) VALUES(?,?,?,?,?,?,?,?)",
         (uid, cid, "youtube", t, "public", "waiting", at(23, 1), manual))
    return cid


@pytest.fixture()
def top(client, monkeypatch, launched):  # noqa: F811
    """An account with one top clip ready to go up."""
    uid = _on(client, top_auto="1", sched_approved="0", daily_posts="6")
    db.x("UPDATE scheduled_posts SET status='cancelled' WHERE status='waiting'")
    c = db.get_clip(clip(project(uid)))
    monkeypatch.setattr(autopost, "candidates", lambda u, cfg=None, now=None, platform=None: [c] if u == uid else [])
    monkeypatch.setattr(autopost, "passed", lambda c, cfg: True)
    return uid, c["id"], launched


def test_every_kind_counts_toward_the_same_number(top):
    uid, cid, up = top
    for mode in ("auto", "auto_top", "scheduled"):
        _posted(uid, 2, mode, at(23, 6), platforms=("youtube", "tiktok"))
    _posted(uid, 3, "manual", at(23, 6))                       # your own posts don't
    assert publishing.posted_today(uid, at(*NOW)) == 6
    autopost.sweep(at(*NOW))
    assert not up
    db.set_setting(uid, "daily_posts", "10")
    autopost.sweep(at(*NOW))
    assert [x[1] for x in up] == [cid]


def test_scheduled_clips_keep_their_place(top):
    uid, cid, up = top
    _posted(uid, 5, "auto_top", at(23, 6))
    later = _schedule(uid, at(23, 22))
    autopost.sweep(at(*NOW))
    assert not up                                              # the sixth is for the scheduled clip
    postplan.sweep(at(23, 22, 1))
    assert [x[1] for x in up] == [later]


def test_scheduled_clips_wait_for_the_next_day_but_your_own_time_stays(top):
    uid, _, up = top
    _posted(uid, 6, "auto_top", at(23, 6))
    a = _schedule(uid, at(23, 14))
    row = next(i for i in postplan.listing(uid, at(*NOW))["items"] if i["clip_id"] == a)
    assert "next day" in row["why"]
    new = clip(project(uid))                                   # a clip scheduled now gets a time tomorrow, not today
    assert postplan.plan(uid, [new], at(*NOW))["times"][0]["at"] >= at(24, 0)
    postplan.sweep(at(*NOW))
    assert not up
    b = _schedule(uid, at(23, 14), manual=1)
    postplan.sweep(at(*NOW))
    assert [x[1] for x in up] == [b]


def test_what_the_page_shows(client):
    uid = _on(client, daily_posts="30")
    _posted(uid, 2, "auto_top", at(23, 6), platforms=("youtube", "tiktok"))
    _posted(uid, 1, "auto_top", at(23, 6), status="error")
    d = publishing.daily_state(uid, now=at(*NOW))
    assert d == {"per_day": 30, "max": 50, "posted": 2, "failed": 1, "fits": [20, 20, 24]}
    posttimes.save(uid, switch=False)
    assert publishing.daily_state(uid, now=at(*NOW))["fits"] is None
    client.put("/api/settings", json={"daily_posts": "12"})
    assert client.get("/api/publishing").json()["daily"]["per_day"] == 12
    assert [publishing.daily_target({"daily_posts": v}) for v in ("", "0", "99", "x")] == [10, 1, 50, 10]


@pytest.mark.parametrize("before, after", [({"top_auto": "1", "top_daily_max": "30", "daily_posts": "8"}, "30"),
                                           ({"top_auto": "0", "top_daily_max": "30", "daily_posts": "8"}, "8"),
                                           ({"top_auto": "1", "daily_posts": "8"}, "10"), ({}, "10")])
def test_the_old_numbers_become_one(client, before, after):
    uid = me(client)
    for k, v in before.items():
        db.set_setting(uid, k, v)
    schema._m37_one_daily_number()
    st = db.get_settings(uid)
    assert st["daily_posts"] == after and "top_daily_max" not in st
