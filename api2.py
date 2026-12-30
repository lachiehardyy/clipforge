"""API for creators, streams, campaigns, instruction profiles, watermarks, the clip library, approve/reject and learning."""
import json
import re
import threading
import time
import traceback
from datetime import datetime

from fastapi import Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

import campaigns
import clip_profiles
import db
import finder
import groups
import keepawake
import monitor
import queuerules
import rising
import permissions
import rules

_adding = threading.Lock()
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _own(table, rid, user):
    row = db.q(f"SELECT * FROM {table} WHERE id=? AND user_id=?", (rid, user["id"]), one=True)
    if not row:
        raise HTTPException(404, "Not found.")
    return row


def _fk(table, rid, user, what):
    """An optional reference to one of this person's own rows (or None)."""
    if rid in (None, "", 0, "0"):
        return None
    try:
        rid = int(rid)
    except (TypeError, ValueError):
        raise HTTPException(400, f"Pick a valid {what}.")
    if not db.q(f"SELECT id FROM {table} WHERE id=? AND user_id=?", (rid, user["id"]), one=True):
        raise HTTPException(400, f"That {what} no longer exists.")
    return rid


def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def stream_json(s):
    out = {k: s[k] for k in ("id", "title", "url", "started", "duration", "state", "status", "project_id", "error",
                             "attempts", "next_try", "platform")}
    out["kind"] = s.get("kind") or "stream"
    return out


def _clip_profile(v):
    v = str(v or "").strip()
    if v and not clip_profiles.valid(v):
        raise HTTPException(400, "Pick a clip profile from the list.")
    return v or None


def creator_json(c):
    latest = db.q("SELECT * FROM streams WHERE creator_id=? ORDER BY COALESCE(started, found) DESC LIMIT 1", (c["id"],), one=True)
    n_done = db.q("SELECT COUNT(*) AS n FROM streams WHERE creator_id=? AND status='done'", (c["id"],), one=True)["n"]
    st = db.get_settings(c["user_id"])
    hour = st.get("scan_hour")
    hour = int(hour) if str(hour or "").isdigit() and int(hour) < 24 else monitor.DEFAULT_SCAN_HOUR
    out = {k: c[k] for k in ("id", "name", "platform", "handle", "url", "channel_id", "status", "permission",
                             "permission_note", "auto", "campaign_id", "profile_id", "watermark_id", "instructions",
                             "found_by", "clip_profile", "last_check", "last_ok", "last_status", "last_error", "fails", "next_retry", "verified")}
    out["link_import"] = True          # footage is always fetched from the creator's link
    out["track"] = c.get("track") if c.get("track") in monitor.TRACK else None
    out["posts"] = c.get("posts") or (None if c["platform"] == "youtube" else "streams")
    out["automation"] = monitor.AUTOMATION[c["platform"]]
    out["latest"] = stream_json(latest) if latest else None
    out["processed"] = n_done
    out["next_scan"] = monitor.next_check(c, st) if c["status"] == "active" else c["next_retry"]
    out["busy"] = c["id"] in monitor._scan_busy
    out["permissions"] = [permissions.to_json(r) for r in permissions.for_creator(c["id"])]
    return out


def _campaign_fields(b, user, partial, cur=None):
    f = {}
    for k, lim in (("name", 120), ("url", 400), ("platforms", 120), ("attribution", 400), ("hashtags", 300),
                   ("editing", 1500), ("restrictions", 1500), ("instructions", 3000)):
        if k in b or not partial:
            f[k] = str(b.get(k) or "").strip()[:lim]
    if "submit_url" in b or not partial:
        su = str(b.get("submit_url") or "").strip()[:400]
        if su and not su.startswith(("http://", "https://")):
            raise HTTPException(400, "The submit page link should start with https://")
        f["submit_url"] = su
    for k in ("tag_youtube", "tag_tiktok"):
        if k in b:
            f[k] = str(b[k] or "").strip()
            if f[k] and not campaigns.HANDLE.match(f[k]):
                raise HTTPException(400, "The account to tag should look like @name.")
    if "only_titles" in b:
        f["only_titles"] = str(b["only_titles"] or "").strip()[:200]
    if "brief" in b or not partial:
        f["brief"] = str(b.get("brief") or "").strip()[:8000]
    if "payout_type" in b or not partial:
        pt = b.get("payout_type") or "none"
        if pt not in ("none", "cpm", "flat", "flat_plus_cpm"):
            raise HTTPException(400, "Pick how the campaign pays.")
        f["payout_type"] = pt
    for k, hi in (("cpm", 10000), ("flat_fee", 1000000), ("budget", 100000000)):
        if k in b or not partial:
            f[k] = _num(b.get(k), 0, hi, 0) if b.get(k) not in (None, "") else None
    if "currency" in b or not partial:
        f["currency"] = (re.sub(r"[^A-Za-z]", "", str(b.get("currency") or "USD"))[:3] or "USD").upper()
    if "submit_minutes" in b or not partial:
        f["submit_minutes"] = int(_num(b.get("submit_minutes"), 5, 1440, 30)) if b.get("submit_minutes") not in (None, "") else 30
    for k in ("approval_required", "auto_publish_ok"):
        if k in b:
            f[k] = 1 if b[k] else 0
    if "joined" in b:          # you say you joined it on the campaign's site; ClipForge never joins for you
        f["joined"] = 1 if b["joined"] else 0
        f["joined_at"] = time.time() if b["joined"] else None
    for k in ("start_date", "end_date"):
        if k in b or not partial:
            v = str(b.get(k) or "").strip()
            if v and not DATE_RE.match(v):
                raise HTTPException(400, "Dates look like 2026-12-31.")
            f[k] = v
    for k in ("min_len", "max_len"):
        if k in b or not partial:
            f[k] = _num(b.get(k), 0, 600, 0) if b.get(k) not in (None, "") else 0
    if "active" in b:
        f["active"] = 1 if b["active"] else 0
    if "watermark_id" in b or not partial:
        f["watermark_id"] = _fk("watermarks", b.get("watermark_id"), user, "watermark")
    if "profile_id" in b or not partial:
        f["profile_id"] = _fk("profiles", b.get("profile_id"), user, "instruction profile")
    if "clip_profile" in b or not partial:
        f["clip_profile"] = _clip_profile(b.get("clip_profile"))
    try:
        f.update(campaigns.video_fields(b, cur))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return f


def _video_changed(before, after):
    return (after.get("video_url") or "") and any(
        (before or {}).get(k) != after.get(k) for k in ("video_url", "video_from", "video_to"))


def _start_campaign_video(before, cid):
    """Saving a campaign with a (new or changed) video, or video window, starts clipping that video."""
    c = db.q("SELECT * FROM campaigns WHERE id=?", (cid,), one=True)
    if _video_changed(before, c) or (c.get("video_url") and not c.get("video_project_id")):
        campaigns.start_video(c)


def save_campaign(user, b, cid=None):
    """Add a campaign, or change one, and start clipping its video when it has a new one. -> the campaign's row.
    Used by the Campaigns page and by campaigninbox.py. Raises HTTPException with a message for the person."""
    cur = _own("campaigns", cid, user) if cid else None
    f = _campaign_fields(b, user, bool(cur), cur)
    if ("name" in f or not cur) and not f["name"]:
        raise HTTPException(400, "Give the campaign a name.")
    lo, hi = (f.get(k, (cur or {}).get(k)) for k in ("min_len", "max_len"))
    if lo and hi and lo > hi:
        raise HTTPException(400, "The minimum length is longer than the maximum.")
    if not cur:
        # a deleted campaign's number is never used again while its videos or submissions still point at it
        cid = db.q("SELECT 1 + MAX(COALESCE((SELECT MAX(id) FROM campaigns), 0), COALESCE((SELECT MAX(campaign_id) FROM projects), 0), "
                   "COALESCE((SELECT MAX(campaign_id) FROM submissions), 0)) AS n", one=True)["n"]
        db.x("INSERT INTO campaigns(id, user_id, " + ", ".join(f) + ", created) VALUES(?,?," + ",".join("?" * len(f)) + ",?)",
             (cid, user["id"], *f.values(), time.time()))
    elif f:
        db.update("campaigns", cid, **f)
    _start_campaign_video(cur, cid)
    return db.q("SELECT * FROM campaigns WHERE id=?", (cid,), one=True)


def remove_campaign(user, cid):
    _own("campaigns", cid, user)
    db.x("UPDATE creators SET campaign_id=NULL WHERE campaign_id=? AND user_id=?", (cid, user["id"]))
    db.x("DELETE FROM submissions WHERE campaign_id=? AND user_id=?", (cid, user["id"]))
    db.x("DELETE FROM campaigns WHERE id=?", (cid,))


def insert_creator(user, plat, handle, url, info, body):
    """Add a creator's row (the channel was looked up already; info is empty when that didn't work). -> its id"""
    return db.x("INSERT INTO creators(user_id, name, platform, handle, url, channel_id, status, permission, "
                "permission_note, auto, campaign_id, profile_id, watermark_id, instructions, verified, created, clip_profile) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (user["id"], info.get("name") or body.get("display") or handle.lstrip("@"), plat, handle, url,
                 str(info["channel_id"]) if info.get("channel_id") else None, "active",
                 0, "", 0 if body.get("auto") is False else 1,
                 _fk("campaigns", body.get("campaign_id"), user, "campaign"),
                 _fk("profiles", body.get("profile_id"), user, "instruction profile"),
                 _fk("watermarks", body.get("watermark_id"), user, "watermark"),
                 str(body.get("instructions") or "")[:2000], 1 if info else 0, time.time(),
                 _clip_profile(body.get("clip_profile"))))


def register(app, current_user, clip_json, project_json, DATA, media):
    # ------------------------------------------------------------------ monitor summary + inbox
    @app.get("/api/monitor")
    def monitor_info(user=Depends(current_user)):
        st = db.get_settings(user["id"])
        hour = st.get("scan_hour")
        hour = int(hour) if str(hour or "").isdigit() and int(hour) < 24 else monitor.DEFAULT_SCAN_HOUR
        return {"tz": "Australia/Perth", "scan_hour": hour, "scan_every": monitor.every_minutes(st),
                "next_scan": monitor.next_scan(time.time(), hour),
                "next_scan_text": monitor.perth_str(monitor.next_scan(time.time(), hour)),
                "platforms": monitor.AUTOMATION, "twitch_api": bool(st.get("twitch_client_id") and st.get("twitch_client_secret")),
                "min_minutes": float(st.get("min_stream_minutes") or monitor.DEFAULT_MIN_MIN),
                "keep_awake": keepawake.status(user["id"]),
                "unread": db.q("SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND seen=0", (user["id"],), one=True)["n"]}

    @app.get("/api/notifications")
    def notifications(user=Depends(current_user)):
        return db.q("SELECT id, text, link, seen, created FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 30",
                    (user["id"],))

    @app.post("/api/notifications/seen")
    def notifications_seen(user=Depends(current_user)):
        db.x("UPDATE notifications SET seen=1 WHERE user_id=?", (user["id"],))
        return {"ok": True}

    # ------------------------------------------------------------------ creators
    @app.get("/api/creators")
    def list_creators(user=Depends(current_user)):
        return [creator_json(c) for c in db.q("SELECT * FROM creators WHERE user_id=? ORDER BY id", (user["id"],))]

    def _scan_bg(cid):
        threading.Thread(target=monitor.scan_creator, args=(cid, True), daemon=True).start()

    def _existing(user, a):
        """The creator you already have for this channel, or None."""
        return db.q("SELECT * FROM creators WHERE user_id=? AND platform=? AND (LOWER(handle)=? OR (channel_id IS NOT NULL "
                    "AND channel_id=?))", (user["id"], a["platform"], a["handle"].lower(), a.get("channel_id") or ""), one=True)

    def _add_found(user, person, a, verified=1):
        """Add one channel found by name. It gets the campaign, clip profile, watermark and instructions of the same
        streamer's channels you already have. Next to a Kick or Twitch channel, only a YouTube channel's live streams
        are clipped: its videos are mostly cut from the same streams."""
        sib = db.q("SELECT * FROM creators WHERE user_id=? AND person=? ORDER BY campaign_id IS NULL, id",
                   (user["id"], person))
        like = sib[0] if sib else {}
        track = "streams" if a["platform"] == "youtube" and any(c["platform"] != "youtube" for c in sib) else None
        return db.x("INSERT INTO creators(user_id, name, platform, handle, url, channel_id, status, permission, permission_note, "
                    "auto, campaign_id, profile_id, watermark_id, instructions, verified, created, clip_profile, track, person) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (user["id"], a["name"][:80], a["platform"], a["handle"], a["url"], a.get("channel_id"), "active", 0, "", 1,
                     like.get("campaign_id"), like.get("profile_id"), like.get("watermark_id"), like.get("instructions") or "",
                     verified, time.time(), like.get("clip_profile"), track, person))

    @app.post("/api/creators/by-name")
    def add_by_name(body: dict = Body(...), user=Depends(current_user)):
        """Just a streamer's name: find their Kick, Twitch and YouTube channels, add the ones that are surely theirs, and
        return the rest for you to pick from (finder.py)."""
        names = finder.split_names(str(body.get("name") or ""))
        if len(names) != 1:
            raise HTTPException(400, "Type one streamer's name.")
        if re.search(r"\.(com|tv|be)(/|$)", names[0], re.I):
            raise HTTPException(400, "That's a link. Paste it in the box below instead.")
        got = finder.find(names[0])
        person = finder.norm(got["name"])
        added, already, maybe = [], [], []
        with _adding:
            fresh = []
            for a in got["accounts"]:
                have = _existing(user, a)
                if have:
                    if a["sure"] or a.get("quiet"):
                        db.update("creators", have["id"], person=person)
                    already.append(a)
                else:
                    (fresh if a["sure"] else maybe).append(a)
            for a in fresh:                        # Kick and Twitch come before YouTube
                cid = _add_found(user, person, a)
                added.append(dict(a, id=cid))
        for a in added:
            _scan_bg(a["id"])
        missing = [p for p in finder.PLATFORMS if p not in got["failed"] and not any(a["platform"] == p for a in got["accounts"])]
        return {"name": got["name"], "person": person, "added": added, "already": already, "maybe": maybe,
                "missing": missing, "failed": [p for p in got["failed"] if not any(a["platform"] == p for a in got["accounts"])]}

    @app.post("/api/creators")
    async def add_creator(request: Request, user=Depends(current_user)):
        body = await request.json()
        try:
            plat, handle, url = monitor.parse_creator(body.get("name") or body.get("url"), body.get("platform"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        if db.q("SELECT id FROM creators WHERE user_id=? AND platform=? AND LOWER(handle)=?",
                (user["id"], plat, handle.lower()), one=True):
            raise HTTPException(400, "You already added that creator.")
        st = db.get_settings(user["id"])
        info, problem = monitor.identify(plat, handle, url, st)
        verified = 1 if info else 0
        if problem and problem[0] == "notfound":
            raise HTTPException(400, problem[1])
        info = info or {}
        if body.get("person"):           # one of the channels "Add by name" found, which you picked yourself
            cid = _add_found(user, str(body["person"])[:80], {
                "platform": plat, "handle": handle, "url": url, "channel_id": info.get("channel_id"),
                "name": info.get("name") or handle.lstrip("@")}, verified)
            _scan_bg(cid)
            return creator_json(db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True))
        cid = insert_creator(user, plat, handle, url, info, body)
        perm_warning = None
        if isinstance(body.get("permission_record"), dict):
            try:
                permissions.create(user["id"], cid, body["permission_record"])
            except permissions.Invalid as e:
                perm_warning = f"Creator added, but the permission wasn't saved: {e}"
        elif body.get("permission"):     # the older one-tick form
            permissions.create(user["id"], cid, {"basis": "direct", "source": str(body.get("permission_note") or "").strip()
                                                 or "Confirmed by you in ClipForge", "platforms": [], "campaign_ids": []})
        _scan_bg(cid)          # a new creator is monitored straight away
        out = creator_json(db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True))
        out["warning"] = perm_warning or (None if verified else (problem[1] if problem else "Could not confirm the account yet."))
        return out

    @app.patch("/api/creators/{cid}")
    async def patch_creator(cid: int, request: Request, user=Depends(current_user)):
        c = _own("creators", cid, user)
        b = await request.json()
        f = {}
        if "name" in b:
            f["name"] = str(b["name"]).strip()[:80] or c["name"]
        if b.get("status") in ("active", "paused"):
            f["status"] = b["status"]
        if "auto" in b:
            f["auto"] = 1 if b["auto"] else 0
        if "instructions" in b:
            f["instructions"] = str(b["instructions"])[:2000]
        if "clip_profile" in b:
            f["clip_profile"] = _clip_profile(b["clip_profile"])
        if "track" in b:
            f["track"] = b["track"] if b["track"] in monitor.TRACK else None
        for key, table, what in (("campaign_id", "campaigns", "campaign"), ("profile_id", "profiles", "instruction profile"),
                                 ("watermark_id", "watermarks", "watermark")):
            if key in b:
                f[key] = _fk(table, b[key], user, what)
        if f:
            db.update("creators", cid, **f)
        granted = False
        if "permission" in b:            # the older one-tick form: tick adds a direct record, untick revokes all
            if b["permission"] and not permissions.check(cid)[0]:
                permissions.create(user["id"], cid, {"basis": "direct", "source": str(b.get("permission_note") or "").strip()
                                                     or "Confirmed by you on " + datetime.now().strftime("%d %b %Y"),
                                                     "platforms": [], "campaign_ids": []})
                granted = True
            elif not b["permission"]:
                permissions.revoke_all(cid)
        if f.get("status") == "active" and c["status"] != "active" or granted:
            _scan_bg(cid)
        return creator_json(db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True))

    # ------------------------------------------------------------------ trending streamers
    @app.get("/api/rising")
    def rising_state(user=Depends(current_user)):
        return rising.state(user["id"])

    @app.post("/api/rising/{rid}/{action}")
    def rising_action(rid: int, action: str, user=Depends(current_user)):
        """add: follow them now. keep: don't drop them when they cool down. dismiss: not this one, now or later."""
        r = _own("rising", rid, user)
        if action == "add":
            if r["status"] not in ("watching", "dropped") or not r["handle"]:
                raise HTTPException(400, "That streamer can't be added any more. Refresh the page.")
            rising.add(user["id"], r)
        elif action == "keep" and r["status"] == "added":
            db.update("rising", rid, status="kept")
        elif action == "dismiss":
            rising.drop(user["id"], r, "You said not this one.", time.time(), "dismissed")
        else:
            raise HTTPException(400, "Unknown action.")
        return rising.state(user["id"])

    @app.delete("/api/creators/{cid}")
    def delete_creator(cid: int, user=Depends(current_user)):
        """Stop monitoring. Projects and clips made from this creator's streams are kept."""
        c = _own("creators", cid, user)
        rising.creator_removed(c)          # never added again by itself
        db.x("DELETE FROM streams WHERE creator_id=?", (cid,))
        db.x("DELETE FROM permissions WHERE creator_id=?", (cid,))
        # the number is given out again to the next creator, who must not inherit these
        db.x("UPDATE projects SET creator_id=NULL WHERE creator_id=?", (cid,))
        db.x("UPDATE live_sessions SET creator_id=NULL WHERE creator_id=?", (cid,))
        db.x("DELETE FROM creators WHERE id=?", (cid,))
        return {"ok": True}

    @app.post("/api/creators/{cid}/scan")
    def scan_one(cid: int, user=Depends(current_user)):
        _own("creators", cid, user)
        if cid in monitor._scan_busy:
            return {"busy": True}
        _scan_bg(cid)
        return {"started": True}

    @app.post("/api/creators/scan")
    def scan_every(user=Depends(current_user)):
        ids = [c["id"] for c in db.q("SELECT id FROM creators WHERE user_id=? AND status='active'", (user["id"],))]
        for i in ids:
            _scan_bg(i)
        return {"started": len(ids)}

    @app.get("/api/creators/{cid}/streams")
    def creator_streams(cid: int, user=Depends(current_user)):
        _own("creators", cid, user)
        rows = db.q("SELECT * FROM streams WHERE creator_id=? ORDER BY COALESCE(started, found) DESC LIMIT 30", (cid,))
        return [stream_json(s) for s in rows]

    @app.post("/api/streams/{sid}/process")
    async def process_stream(sid: int, request: Request, user=Depends(current_user)):
        s = _own("streams", sid, user)
        if s["state"] == "live":
            raise HTTPException(400, "This stream is still live. Try again once it has ended and the replay is up.")
        if s["state"] == "upcoming":
            raise HTTPException(400, "This stream has not started yet.")
        pid = monitor.queue_stream(sid, manual=True)      # never makes a second project for the same stream
        if not pid:
            raise HTTPException(400, "Couldn't start this stream. Press Check now and try again.")
        return {"project_id": pid}

    @app.post("/api/streams/{sid}/retry")
    def retry_stream(sid: int, user=Depends(current_user)):
        _own("streams", sid, user)
        monitor.retry_now(sid)
        return {"ok": True}

    # ------------------------------------------------------------------ footage permission records
    @app.get("/api/creators/{cid}/permissions")
    def list_permissions(cid: int, user=Depends(current_user)):
        _own("creators", cid, user)
        return [permissions.to_json(r) for r in permissions.for_creator(cid)]

    @app.post("/api/creators/{cid}/permissions")
    async def add_permission(cid: int, request: Request, user=Depends(current_user)):
        _own("creators", cid, user)
        try:
            rec = permissions.create(user["id"], cid, await request.json())
        except permissions.Invalid as e:
            raise HTTPException(400, str(e))
        _scan_bg(cid)
        return permissions.to_json(rec)

    @app.patch("/api/permissions/{rid}")
    async def edit_permission(rid: int, request: Request, user=Depends(current_user)):
        rec = _own("permissions", rid, user)
        try:
            rec = permissions.update(user["id"], rec, await request.json())
        except permissions.Invalid as e:
            raise HTTPException(400, str(e))
        return permissions.to_json(rec)

    @app.delete("/api/permissions/{rid}")
    def delete_permission(rid: int, user=Depends(current_user)):
        """Permission records are evidence, so they are revoked (kept, marked revoked) rather than erased."""
        rec = _own("permissions", rid, user)
        return permissions.to_json(permissions.update(user["id"], rec, {"status": "revoked"}))

    @app.get("/api/permissions/check")
    def check_permission(creator_id: int, platform: str = "", campaign_id: int = 0, user=Depends(current_user)):
        _own("creators", creator_id, user)
        ok, why, rec = permissions.check(creator_id, platform or None, campaign_id or None)
        return {"ok": ok, "reason": why, "record_id": rec["id"] if rec else None}

    # ------------------------------------------------------------------ campaigns
    def campaign_json(c):
        crs = db.q("SELECT id, name, platform FROM creators WHERE campaign_id=? AND user_id=?", (c["id"], c["user_id"]))
        n = db.q("SELECT COUNT(*) AS n FROM clips k JOIN projects p ON p.id=k.project_id WHERE p.campaign_id=?",
                 (c["id"],), one=True)["n"]
        out = {k: c[k] for k in ("id", "name", "url", "start_date", "end_date", "platforms", "min_len", "max_len",
                                 "watermark_id", "profile_id", "attribution", "hashtags", "editing", "restrictions",
                                 "instructions", "active", "payout_type", "cpm", "flat_fee", "budget", "currency",
                                 "approval_required", "brief", "joined", "joined_at", "auto_publish_ok", "submit_minutes",
                                 "clip_profile", "submit_url", "video_url", "video_from", "video_to",
                                 "tag_youtube", "tag_tiktok", "only_titles")}
        vp = db.get_project(c["video_project_id"]) if c.get("video_project_id") else None
        out["video_project"] = {"id": vp["id"], "status": vp["status"], "message": vp["message"],
                                "title": vp["title"]} if vp else None
        out["analysis"] = rules._j(c["analysis"], None)
        out["money"] = campaigns.money(c)
        out["creators"] = crs
        out["clips"] = n
        return out

    @app.get("/api/campaigns")
    def list_campaigns(user=Depends(current_user)):
        return [campaign_json(c) for c in db.q("SELECT * FROM campaigns WHERE user_id=? ORDER BY id", (user["id"],))]

    @app.post("/api/campaigns")
    async def add_campaign(request: Request, user=Depends(current_user)):
        return campaign_json(save_campaign(user, await request.json()))

    @app.patch("/api/campaigns/{cid}")
    async def patch_campaign(cid: int, request: Request, user=Depends(current_user)):
        return campaign_json(save_campaign(user, await request.json(), cid))

    @app.delete("/api/campaigns/{cid}")
    def delete_campaign(cid: int, user=Depends(current_user)):
        remove_campaign(user, cid)
        return {"ok": True}

    @app.post("/api/campaigns/{cid}/creators")
    async def campaign_creators(cid: int, request: Request, user=Depends(current_user)):
        """Choose which creators belong to this campaign. They start being monitored with its rules;
        optionally everyone else is paused (switching campaigns)."""
        _own("campaigns", cid, user)
        b = await request.json()
        ids = {int(i) for i in (b.get("creator_ids") or []) if str(i).isdigit()}
        mine = {c["id"]: c for c in db.q("SELECT * FROM creators WHERE user_id=?", (user["id"],))}
        for i, c in mine.items():
            if i in ids:
                db.update("creators", i, campaign_id=cid, status="active")
                if c["campaign_id"] != cid or c["status"] != "active":
                    _scan_bg(i)
            else:
                if c["campaign_id"] == cid:
                    db.update("creators", i, campaign_id=None)
                if b.get("pause_others"):
                    db.update("creators", i, status="paused")
        return campaign_json(db.q("SELECT * FROM campaigns WHERE id=?", (cid,), one=True))

    # ------------------------------------------------------------------ clip profiles (the library of 13)
    @app.get("/api/clip-profiles")
    def list_clip_profiles(user=Depends(current_user)):
        crs = db.q("SELECT id, name, platform, clip_profile FROM creators WHERE user_id=?", (user["id"],))
        cps = db.q("SELECT id, name, clip_profile FROM campaigns WHERE user_id=?", (user["id"],))
        out = []
        notes = clip_profiles.notes_for(user["id"])
        for p in clip_profiles.library():
            p["notes"] = notes.get(p["key"]) or clip_profiles.note_json(None)
            p["has_notes"] = clip_profiles.has_note(p["notes"])
            p["creators"] = [{"id": c["id"], "name": c["name"], "platform": c["platform"]} for c in crs if c["clip_profile"] == p["key"]]
            p["campaigns"] = [{"id": c["id"], "name": c["name"]} for c in cps if c["clip_profile"] == p["key"]]
            p["best_fit_clips"] = db.q("SELECT COUNT(*) AS n FROM clips k JOIN projects j ON j.id=k.project_id "
                                       "WHERE j.user_id=? AND k.judge LIKE ?", (user["id"], f'%"best_fit": "{p["key"]}"%'), one=True)["n"]
            out.append(p)
        legacy = []
        for r in db.q("SELECT * FROM profiles WHERE user_id=? ORDER BY id", (user["id"],)):
            j = profile_json(r)
            j["suggested"] = clip_profiles.guess_for_text(f"{r['name']} {r['instructions']}")
            j["creators"] = [c["name"] for c in db.q("SELECT name FROM creators WHERE profile_id=?", (r["id"],))]
            j["campaigns"] = [c["name"] for c in db.q("SELECT name FROM campaigns WHERE profile_id=?", (r["id"],))]
            legacy.append(j)
        return {"profiles": out, "default": clip_profiles.DEFAULT, "legacy": legacy, "priority_keys": rules.PRIORITY_KEYS,
                "note": "Every profile works without the local AI. With it, the AI gets the profile's own instructions as a second opinion."}

    @app.put("/api/clip-profiles/{key}/notes")
    async def save_clip_profile_notes(key: str, request: Request, user=Depends(current_user)):
        """Your own instructions for one clip profile: what to look for, what to avoid, which kinds of moment count more."""
        if key not in clip_profiles.BY_KEY:
            raise HTTPException(404, "No such clip profile.")
        b = await request.json()
        pr = b.get("priorities") if isinstance(b.get("priorities"), dict) else {}
        pr = {k: int(_num(v, 0, 3, 1)) for k, v in pr.items() if k in rules.PRIORITY_KEYS}
        return clip_profiles.save_note(user["id"], key, str(b.get("instructions") or ""), str(b.get("avoid") or ""), pr)

    @app.post("/api/profiles/{pid}/merge")
    async def merge_profile(pid: int, request: Request, user=Depends(current_user)):
        """Move saved instructions into a clip profile: the text, avoid list and priorities join that profile's own
        instructions, creators and campaigns stop using the old entry, and the old entry is removed."""
        old = _own("profiles", pid, user)
        key = str((await request.json()).get("key") or "")
        if key not in clip_profiles.BY_KEY:
            raise HTTPException(400, "Pick a clip profile from the list.")
        cur = clip_profiles.notes_for(user["id"]).get(key) or clip_profiles.note_json(None)
        join = lambda a, b: "\n".join(x for x in ((a or "").strip(), (b or "").strip()) if x)
        old_pr = rules._j(old["priorities"], {})
        pr = {k: (cur["priorities"].get(k) if cur["priorities"].get(k, 1) != 1 else old_pr.get(k, 1)) for k in rules.PRIORITY_KEYS}
        ins = cur["instructions"] if (old["instructions"] or "").strip() in cur["instructions"] else join(cur["instructions"], old["instructions"])
        av = cur["avoid"] if (old["avoid"] or "").strip() in cur["avoid"] else join(cur["avoid"], old["avoid"])
        note = clip_profiles.save_note(user["id"], key, ins, av, pr)
        # creators and campaigns keep their clip profile pick (usually "auto": every profile runs on every clip);
        # the moved instructions now count whenever this profile judges a clip
        moved = {"creators": 0, "campaigns": 0}
        for table in ("creators", "campaigns"):
            for r in db.q(f"SELECT id FROM {table} WHERE profile_id=? AND user_id=?", (pid, user["id"])):
                db.update(table, r["id"], profile_id=None)
                moved[table] += 1
        db.x("DELETE FROM profiles WHERE id=?", (pid,))
        return {"ok": True, "key": key, "notes": note, "moved": moved}

    @app.post("/api/clip-profiles/try")
    async def try_clip_profiles(request: Request, user=Depends(current_user)):
        """Score a line or two of transcript under every profile, so you can see how differently each one judges it."""
        text = re.sub(r"\s+", " ", str((await request.json()).get("text") or "")).strip()[:2000]
        if len(text.split()) < 3:
            raise HTTPException(400, "Type or paste at least a sentence of what is said.")
        try:
            import intel
            terms = intel.active_terms(user["id"])
        except Exception:
            terms = []
        return {"results": clip_profiles.try_text(text, terms)}

    # ------------------------------------------------------------------ instruction profiles
    def profile_json(p):
        out = {k: p[k] for k in ("id", "name", "instructions", "avoid")}
        out["priorities"] = rules._j(p["priorities"], {})
        out["used_by"] = db.q("SELECT COUNT(*) AS n FROM creators WHERE profile_id=?", (p["id"],), one=True)["n"] + \
            db.q("SELECT COUNT(*) AS n FROM campaigns WHERE profile_id=?", (p["id"],), one=True)["n"]
        return out

    def _profile_fields(b, partial):
        f = {}
        for k, lim in (("name", 80), ("instructions", 3000), ("avoid", 1500)):
            if k in b or not partial:
                f[k] = str(b.get(k) or "").strip()[:lim]
        if "priorities" in b or not partial:
            pr = b.get("priorities") if isinstance(b.get("priorities"), dict) else {}
            f["priorities"] = json.dumps({k: int(_num(v, 0, 3, 1)) for k, v in pr.items() if k in rules.PRIORITY_KEYS})
        return f

    @app.get("/api/profiles")
    def list_profiles(user=Depends(current_user)):
        return {"profiles": [profile_json(p) for p in db.q("SELECT * FROM profiles WHERE user_id=? ORDER BY id", (user["id"],))],
                "priority_keys": rules.PRIORITY_KEYS}

    @app.post("/api/profiles")
    async def add_profile(request: Request, user=Depends(current_user)):
        f = _profile_fields(await request.json(), False)
        if not f["name"]:
            raise HTTPException(400, "Give the profile a name.")
        pid = db.x("INSERT INTO profiles(user_id, name, instructions, avoid, priorities, created) VALUES(?,?,?,?,?,?)",
                   (user["id"], f["name"], f["instructions"], f["avoid"], f["priorities"], time.time()))
        return profile_json(db.q("SELECT * FROM profiles WHERE id=?", (pid,), one=True))

    @app.patch("/api/profiles/{pid}")
    async def patch_profile(pid: int, request: Request, user=Depends(current_user)):
        _own("profiles", pid, user)
        f = _profile_fields(await request.json(), True)
        if "name" in f and not f["name"]:
            raise HTTPException(400, "Give the profile a name.")
        if f:
            db.update("profiles", pid, **f)
        return profile_json(db.q("SELECT * FROM profiles WHERE id=?", (pid,), one=True))

    @app.delete("/api/profiles/{pid}")
    def delete_profile(pid: int, user=Depends(current_user)):
        _own("profiles", pid, user)
        db.x("UPDATE creators SET profile_id=NULL WHERE profile_id=? AND user_id=?", (pid, user["id"]))
        db.x("UPDATE campaigns SET profile_id=NULL WHERE profile_id=? AND user_id=?", (pid, user["id"]))
        db.x("DELETE FROM profiles WHERE id=?", (pid,))
        return {"ok": True}

    # ------------------------------------------------------------------ watermarks
    def wm_json(w):
        out = {k: w[k] for k in ("id", "name", "kind", "text", "size", "pos", "opacity", "start", "duration", "enabled")}
        out["creator_ids"] = [r["id"] for r in db.q("SELECT id FROM creators WHERE watermark_id=? ORDER BY id", (w["id"],))]
        out["campaign_ids"] = [r["id"] for r in db.q("SELECT id FROM campaigns WHERE watermark_id=? ORDER BY id", (w["id"],))]
        out["used_by"] = len(out["creator_ids"]) + len(out["campaign_ids"])
        return out

    def _ids(v):
        """A list of ids from a JSON list or a '1,2,3' form value. None means 'not sent' (leave as is)."""
        if v is None:
            return None
        if isinstance(v, str):
            v = [x for x in v.split(",") if x.strip()]
        out = []
        for x in v if isinstance(v, (list, tuple)) else []:
            try:
                out.append(int(x))
            except (TypeError, ValueError):
                pass
        return out

    def _wm_targets(wid, user, creator_ids, campaign_ids):
        """Put this watermark on exactly the creators and campaigns picked (each holds one watermark),
        and take it off any others. Clips from everyone else get no watermark from it."""
        for table, ids in (("creators", creator_ids), ("campaigns", campaign_ids)):
            if ids is None:
                continue
            db.x(f"UPDATE {table} SET watermark_id=NULL WHERE watermark_id=? AND user_id=?", (wid, user["id"]))
            for i in ids:
                db.x(f"UPDATE {table} SET watermark_id=? WHERE id=? AND user_id=?", (wid, i, user["id"]))

    def _wm_fields(b):
        f = {"size": _num(b.get("size"), 0.05, 0.9, 0.25), "opacity": _num(b.get("opacity"), 0.05, 1.0, 0.8),
             "start": _num(b.get("start"), 0, 3600, 0), "duration": _num(b.get("duration"), 0, 3600, 0),
             "pos": b.get("pos") if b.get("pos") in rules.POSITIONS else "tr"}
        if "enabled" in b:
            f["enabled"] = 1 if str(b["enabled"]).lower() not in ("0", "false", "") else 0
        return f

    @app.get("/api/watermarks")
    def list_watermarks(user=Depends(current_user)):
        return [wm_json(w) for w in db.q("SELECT * FROM watermarks WHERE user_id=? ORDER BY id", (user["id"],))]

    @app.post("/api/watermarks")
    async def add_watermark(name: str = Form(""), kind: str = Form("image"), text: str = Form(""),
                            size: str = Form("0.25"), pos: str = Form("tr"), opacity: str = Form("0.8"),
                            start: str = Form("0"), duration: str = Form("0"), file: UploadFile = File(None),
                            creator_ids: str = Form(None), campaign_ids: str = Form(None),
                            user=Depends(current_user)):
        name = name.strip()[:80]
        if not name:
            raise HTTPException(400, "Give the watermark a name.")
        f = _wm_fields({"size": size, "pos": pos, "opacity": opacity, "start": start, "duration": duration})
        if kind == "text":
            text = re.sub(r"\s+", " ", text).strip()[:60]
            if not text:
                raise HTTPException(400, "Type the watermark text.")
            wid = db.x("INSERT INTO watermarks(user_id, name, kind, text, size, pos, opacity, start, duration, created) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)", (user["id"], name, "text", text, f["size"], f["pos"], f["opacity"],
                                                        f["start"], f["duration"], time.time()))
        else:
            if file is None or not file.filename:
                raise HTTPException(400, "Choose a PNG file for the watermark.")
            raw = file.file.read(6 * 1024 * 1024 + 1)
            if len(raw) > 6 * 1024 * 1024:
                raise HTTPException(400, "That image is over 6 MB. Use a smaller PNG.")
            from io import BytesIO
            from PIL import Image
            try:
                im = Image.open(BytesIO(raw))
                if im.format != "PNG":
                    raise ValueError
                im = im.convert("RGBA")
            except Exception:
                raise HTTPException(400, "That isn't a PNG image. Export your logo as a transparent PNG.")
            if im.width > 1200:
                im = im.resize((1200, max(1, int(im.height * 1200 / im.width))))
            wid = db.x("INSERT INTO watermarks(user_id, name, kind, size, pos, opacity, start, duration, created) "
                       "VALUES(?,?,?,?,?,?,?,?,?)", (user["id"], name, "image", f["size"], f["pos"], f["opacity"],
                                                     f["start"], f["duration"], time.time()))
            rel = f"watermarks/wm_{wid}.png"
            im.save(DATA / rel)
            db.update("watermarks", wid, file=rel)
        _wm_targets(wid, user, _ids(creator_ids), _ids(campaign_ids))
        return wm_json(db.q("SELECT * FROM watermarks WHERE id=?", (wid,), one=True))

    @app.patch("/api/watermarks/{wid}")
    async def patch_watermark(wid: int, request: Request, user=Depends(current_user)):
        w = _own("watermarks", wid, user)
        b = await request.json()
        merged = {**{k: w[k] for k in ("size", "pos", "opacity", "start", "duration")}, **b}
        f = _wm_fields(merged)
        if "enabled" in b:
            f["enabled"] = 1 if b["enabled"] else 0
        if "name" in b and str(b["name"]).strip():
            f["name"] = str(b["name"]).strip()[:80]
        if w["kind"] == "text" and "text" in b:
            t = re.sub(r"\s+", " ", str(b["text"])).strip()[:60]
            if not t:
                raise HTTPException(400, "Type the watermark text.")
            f["text"] = t
        db.update("watermarks", wid, **f)
        _wm_targets(wid, user, _ids(b.get("creator_ids")), _ids(b.get("campaign_ids")))
        return wm_json(db.q("SELECT * FROM watermarks WHERE id=?", (wid,), one=True))

    @app.delete("/api/watermarks/{wid}")
    def delete_watermark(wid: int, user=Depends(current_user)):
        w = _own("watermarks", wid, user)
        db.x("UPDATE creators SET watermark_id=NULL WHERE watermark_id=? AND user_id=?", (wid, user["id"]))
        db.x("UPDATE campaigns SET watermark_id=NULL WHERE watermark_id=? AND user_id=?", (wid, user["id"]))
        if w["file"]:
            (DATA / w["file"]).unlink(missing_ok=True)
        db.x("DELETE FROM watermarks WHERE id=?", (wid,))
        return {"ok": True}

    @app.get("/media/watermark/{wid}")
    def media_watermark(wid: int, user=Depends(current_user)):
        w = _own("watermarks", wid, user)
        path = rules.text_png(w["text"]) if w["kind"] == "text" else DATA / (w["file"] or "")
        if not path or not path.exists():
            raise HTTPException(404, "No image.")
        return FileResponse(path, media_type="image/png")

    # ------------------------------------------------------------------ library
    def _day(s, end=False):
        if not DATE_RE.match(s or ""):
            return None
        t = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=monitor.PERTH).timestamp()
        return t + 86400 if end else t

    @app.get("/api/library")
    def library(creator_id: int = 0, campaign_id: int = 0, status: str = "", q: str = "", date_from: str = "",
                date_to: str = "", sort: str = "newest", limit: int = 60, offset: int = 0, user=Depends(current_user)):
        where, args = ["p.user_id=?"], [user["id"]]
        where.append("NOT (c.auto_posted IS NOT NULL AND c.cleared IS NOT NULL)")   # auto-posted, and its video is gone
        if creator_id:
            where.append("p.creator_id=?"); args.append(creator_id)
        if campaign_id:
            where.append("p.campaign_id=?"); args.append(campaign_id)
        if status == "approved":
            where.append("c.decision='approved'")
        elif status == "rejected":
            where.append("c.decision='rejected'")
        elif status == "pending":          # ready, undecided, and passed the quality check (or not checked yet)
            where.append("c.decision IS NULL AND c.status='ready' AND (c.qc IS NULL OR json_extract(c.qc,'$.ok') IS NOT 0)")
            where.append("c.auto_posted IS NULL")      # posted by itself: shown above the queue instead
            where.append(queuerules.WAITING)
            try:
                floor = int(db.get_settings(user["id"]).get("judge_min_score") or 0)
            except ValueError:
                floor = 0
            easier = ",".join(str(int(i)) for i in sorted(queuerules.video_projects(user["id"]))) or "NULL"
            if floor > 0:          # (a one-video campaign's clips have their own, lower bar)
                where.append("(c.judge IS NULL OR json_extract(c.judge,'$.total') >= ? OR "
                             f"COALESCE(c.project_id IN ({easier}),0))"); args.append(floor)
            hidden = queuerules.held_back(user["id"])    # under your quality bar, or past the stream's clip limit
            if hidden:
                where.append(f"c.id NOT IN ({','.join(str(int(i)) for i in sorted(hidden))})")
        elif status == "held_back":
            hidden = queuerules.held_back(user["id"])
            where.append(f"c.id IN ({','.join(str(int(i)) for i in sorted(hidden)) or 'NULL'})")
        elif status == "let_go":           # the AI took it out of the queue (triage.py)
            where.append("c.let_go IS NOT NULL")
        elif status == "needs_fixes":
            where.append("(c.qa='fail' OR json_extract(c.qc,'$.ok') IS 0)")
        elif status == "below_min":
            try:
                floor = int(db.get_settings(user["id"]).get("judge_min_score") or 0)
            except ValueError:
                floor = 0
            easier = ",".join(str(int(i)) for i in sorted(queuerules.video_projects(user["id"]))) or "NULL"
            where.append("c.decision IS NULL AND json_extract(c.judge,'$.total') < ? AND "
                         f"NOT COALESCE(c.project_id IN ({easier}),0)"); args.append(floor)
        elif status in ("ready", "queued", "rendering", "error"):
            where.append("c.status=?"); args.append(status)
        if q.strip():
            where.append("(c.title LIKE ? OR c.transcript LIKE ? OR p.title LIKE ?)")
            args += [f"%{q.strip()}%"] * 3
        d0, d1 = _day(date_from), _day(date_to, True)
        if d0:
            where.append("c.created>=?"); args.append(d0)
        if d1:
            where.append("c.created<?"); args.append(d1)
        order = {"score": "c.score DESC, c.id DESC",
                 "judge": "COALESCE(json_extract(c.judge,'$.total'), c.score) DESC, c.id DESC", "creator": "COALESCE(cr.name, p.creator_name, '~') COLLATE NOCASE, c.score DESC",
                 "campaign": "cp.name IS NULL, cp.name COLLATE NOCASE, c.score DESC",
                 "status": "c.status, c.decision IS NOT NULL, c.score DESC"}.get(sort, "c.created DESC, c.id DESC")
        base = ("FROM clips c JOIN projects p ON p.id=c.project_id LEFT JOIN creators cr ON cr.id=p.creator_id "
                "LEFT JOIN campaigns cp ON cp.id=p.campaign_id WHERE " + " AND ".join(where))
        total = db.q("SELECT COUNT(*) AS n " + base, args, one=True)["n"]
        cols = ("SELECT c.*, p.title AS ptitle, p.id AS pid, p.creator_name AS pcname, p.platform AS pplat, "
                "cr.name AS cname, cr.platform AS cplat, cp.name AS campname " + base)
        lim, off = max(1, min(limit, 200)), max(0, offset)
        if sort == "stream":     # grouped by source stream/video, newest stream first, best clip first inside each
            rows = db.q(cols + " ORDER BY c.score DESC, c.id DESC", args)
        else:
            rows = db.q(cols + f" ORDER BY {order} LIMIT ? OFFSET ?", [*args, lim, off])
        src = groups.for_projects(user["id"], [r["pid"] for r in rows])
        out = []
        for r in rows:
            j = clip_json(r)
            j.update(project_id=r["pid"], project_title=r["ptitle"], creator=r["cname"] or r["pcname"],
                     platform=r["cplat"] or r["pplat"], campaign=r["campname"], created=r["created"],
                     source=src.get(r["pid"]))
            out.append(j)
        if sort == "stream":
            newest = {}
            for j in out:
                g = j["source"] or {"key": f"p{j['project_id']}", "released": j["created"]}
                newest[g["key"]] = max(newest.get(g["key"], 0), g["released"] or 0)
            out.sort(key=lambda j: (-newest[(j["source"] or {}).get("key", f"p{j['project_id']}")],
                                    (j["source"] or {}).get("key", f"p{j['project_id']}"), -(j["score"] or 0), -j["id"]))
            out = out[off:off + lim]
        return {"total": total, "clips": out}

    @app.delete("/api/clips/{cid}")
    def delete_clip(cid: int, user=Depends(current_user)):
        c = db.get_clip(cid, user["id"])
        if not c:
            raise HTTPException(404, "Clip not found.")
        if c["status"] in ("queued", "rendering"):
            raise HTTPException(400, "Wait for this clip to finish rendering first.")
        for f in [c["file"], c["thumb"], *[v["file"] for v in db.q("SELECT file FROM clip_versions WHERE clip_id=?", (cid,))],
                  *[v["thumb"] for v in db.q("SELECT thumb FROM clip_versions WHERE clip_id=?", (cid,))]]:
            if f:
                (DATA / f).unlink(missing_ok=True)
        try:
            import wideview
            wideview.drop(c)
        except Exception:
            traceback.print_exc()
        for t in ("feedback", "clip_versions", "publishes", "trims"):
            db.x(f"DELETE FROM {t} WHERE clip_id=?", (cid,))
        db.x("DELETE FROM clips WHERE id=?", (cid,))
        return {"ok": True}

    @app.post("/api/clips/{cid}/decision")
    async def clip_decision(cid: int, request: Request, user=Depends(current_user)):
        c = db.get_clip(cid, user["id"])
        if not c:
            raise HTTPException(404, "Clip not found.")
        b = await request.json()
        v = b.get("verdict")
        if v not in ("approved", "rejected", "none"):
            raise HTTPException(400, "Choose approve or reject.")
        rules.record_feedback(c, user["id"], v, str(b.get("reason") or ""))
        if v in ("approved", "rejected"):
            try:
                import intel
                intel.maybe_train(user["id"], db.get_settings(user["id"]))
            except Exception:
                traceback.print_exc()
        try:                      # "Post approved clips by themselves": it gets the next free posting time
            import postplan
            postplan.on_decision(user["id"], cid, v)
        except Exception:
            traceback.print_exc()
        return {"ok": True, "decision": v if v != "none" else None}

    @app.get("/api/learning")
    def learning(user=Depends(current_user)):
        L = rules.learned(user["id"])
        L["reject_reasons"] = rules.REJECT_REASONS
        try:
            import trimlearn
            L["trims"] = trimlearn.summary(user["id"])
        except Exception:
            traceback.print_exc()
        return L

    @app.delete("/api/learning")
    def reset_learning(user=Depends(current_user)):
        db.x("DELETE FROM feedback WHERE user_id=?", (user["id"],))
        db.x("DELETE FROM trims WHERE user_id=?", (user["id"],))
        return {"ok": True}

    # ------------------------------------------------------------------ render history
    @app.get("/api/clips/{cid}/versions")
    def clip_versions(cid: int, user=Depends(current_user)):
        c = db.get_clip(cid, user["id"])
        if not c:
            raise HTTPException(404, "Clip not found.")
        out = []
        for v in db.q("SELECT * FROM clip_versions WHERE clip_id=? ORDER BY id DESC", (cid,)):
            s = rules._j(v["settings"], {})
            out.append({"id": v["id"], "version": v["version"], "created": v["created"], "current": v["file"] == c["file"],
                        "start": s.get("t0"), "end": s.get("t1"), "layout": s.get("layout"),
                        "watermark": bool(rules._j(s.get("wm"), None) and rules._j(s.get("wm"), {}).get("mode") == "on"),
                        "exists": (DATA / v["file"]).exists()})
        return out

    @app.get("/media/clipversion/{vid}")
    def media_version(vid: int, user=Depends(current_user)):
        v = db.q("SELECT v.* FROM clip_versions v JOIN clips c ON c.id=v.clip_id JOIN projects p ON p.id=c.project_id "
                 "WHERE v.id=? AND p.user_id=?", (vid, user["id"]), one=True)
        if not v:
            raise HTTPException(404, "Not found.")
        return media(v["file"], "video/mp4")

    @app.post("/api/clips/{cid}/revert")
    async def clip_revert(cid: int, request: Request, user=Depends(current_user)):
        import pipeline
        if not db.get_clip(cid, user["id"]):
            raise HTTPException(404, "Clip not found.")
        b = await request.json()
        try:
            pipeline.revert_clip(cid, int(b.get("version_id")))
        except (TypeError, ValueError):
            raise HTTPException(400, "Pick a version.")
        except RuntimeError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}
