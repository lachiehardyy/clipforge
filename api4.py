"""Endpoints for Social Intelligence (trends, humour, performance, scoring versions), campaign briefs, match scores,
submissions and earnings, and publishing jobs and modes."""
import asyncio
import json
import time

from fastapi import Depends, HTTPException, Request

import alerts
import campaigns
import crsubmit
import handpost
import db
import intel
import publish
import publishing


def register(app, current_user, data_dir):

    def own_clip(cid, user):
        c = db.get_clip(cid, user["id"])
        if not c:
            raise HTTPException(404, "Clip not found.")
        return c

    def own_campaign(cid, user):
        c = db.q("SELECT * FROM campaigns WHERE id=? AND user_id=?", (cid, user["id"]), one=True)
        if not c:
            raise HTTPException(404, "Campaign not found.")
        return c

    # ------------------------------------------------------------------ editing styles (editstyle.py, stylelearn.py)
    @app.get("/api/edit-styles")
    def edit_styles(user=Depends(current_user)):
        import captionkit
        import editstyle
        import stylelearn
        st = db.get_settings(user["id"])
        return {"mode": st.get("edit_style") or "auto", "modes": [["auto", "Match the creator (recommended)"]]
                + [[k, editstyle.LABELS[k] + " style for everything"] for k in editstyle.CATEGORIES] + [["off", "Off"]],
                "categories": stylelearn.insights(user["id"]), "captions": captionkit.status()}

    # ------------------------------------------------------------------ trends
    @app.get("/api/trends")
    def trends(user=Depends(current_user)):
        st = db.get_settings(user["id"])
        intel.sync_google(user["id"], data_dir, st.get("trends_geo") or "US")
        now = time.time()
        rows = db.q("SELECT * FROM trends WHERE user_id=? ORDER BY (expires IS NOT NULL AND expires<?), source, term",
                    (user["id"], now))
        return [intel.trend_json(r, now) for r in rows]

    @app.post("/api/trends")
    async def add_trend(request: Request, user=Depends(current_user)):
        b = await request.json()
        try:
            tid = intel.add_trend(user["id"], b.get("term"), b.get("category") or "topic", b.get("evidence") or "",
                                  b.get("days") or intel.MANUAL_TTL_DAYS)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return intel.trend_json(db.q("SELECT * FROM trends WHERE id=?", (tid,), one=True))

    @app.post("/api/trends/refresh")
    def refresh_trends(user=Depends(current_user)):
        import scoring
        st = db.get_settings(user["id"])
        try:
            (data_dir / "trends_cache.json").unlink(missing_ok=True)
        except Exception:
            pass
        terms = scoring.get_trends(data_dir, st.get("trends_geo") or "US", refresh=True)
        n = intel.sync_google(user["id"], data_dir, st.get("trends_geo") or "US")
        return {"ok": True, "fetched": n, "message": f"Fetched {n} trending searches from Google Trends." if n else
                "Google Trends couldn't be reached right now. Your own trends still count.", "total_terms": len(terms)}

    @app.patch("/api/trends/{tid}")
    async def patch_trend(tid: int, request: Request, user=Depends(current_user)):
        r = db.q("SELECT * FROM trends WHERE id=? AND user_id=?", (tid, user["id"]), one=True)
        if not r:
            raise HTTPException(404, "Trend not found.")
        b = await request.json()
        if "active" in b:
            db.update("trends", tid, active=1 if b["active"] else 0)
        return intel.trend_json(db.q("SELECT * FROM trends WHERE id=?", (tid,), one=True))

    @app.delete("/api/trends/{tid}")
    def delete_trend(tid: int, user=Depends(current_user)):
        db.x("DELETE FROM trends WHERE id=? AND user_id=?", (tid, user["id"]))
        return {"ok": True}

    # ------------------------------------------------------------------ humour, ranker, versions
    @app.get("/api/intel")
    def intel_summary(user=Depends(current_user)):
        uid = user["id"]
        st = db.get_settings(uid)
        rows = db.q("SELECT c.judge, c.decision, c.transcript FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.judge IS NOT NULL", (uid,))
        cats = {k: {"key": k, "label": label, "about": desc, "clips": 0, "approved": 0, "rejected": 0} for k, label, desc, _ in intel.HUMOUR}
        for r in rows:
            j = json.loads(r["judge"] or "{}")
            for h in (j["humour"] if "humour" in j else intel.humour(r["transcript"] or "")):
                if h["key"] in cats:
                    cats[h["key"]]["clips"] += 1
                    if r["decision"] in ("approved", "rejected"):
                        cats[h["key"]][r["decision"]] += 1
        weights, ver = intel.active_weights(uid)
        try:
            need = int(st.get("ranker_min_outcomes") or intel.DEFAULT_MIN_OUTCOMES)
        except ValueError:
            need = intel.DEFAULT_MIN_OUTCOMES
        versions = [{"id": v["id"], "name": v["name"], "kind": v["kind"], "weights": json.loads(v["weights"] or "{}"),
                     "trained_on": v["trained_on"], "metrics": json.loads(v["metrics"] or "{}"), "active": bool(v["active"]),
                     "created": v["created"]} for v in db.q("SELECT * FROM score_versions WHERE user_id=? ORDER BY id DESC", (uid,))]
        return {"humour": sorted(cats.values(), key=lambda c: -c["clips"]), "weights": weights, "version": ver,
                "spec_weights": __import__("judge").WEIGHTS, "outcomes": len(intel.outcomes(uid)), "needed": need,
                "auto_train": st.get("ranker_auto") != "0", "versions": versions, "compare": intel.compare(uid)}

    @app.post("/api/intel/train")
    def train(user=Depends(current_user)):
        st = db.get_settings(user["id"])
        try:
            need = int(st.get("ranker_min_outcomes") or intel.DEFAULT_MIN_OUTCOMES)
        except ValueError:
            need = intel.DEFAULT_MIN_OUTCOMES
        return intel.train(user["id"], need)

    @app.post("/api/score_versions/{vid}/activate")
    def activate(vid: int, user=Depends(current_user)):
        if vid == 0:          # back to the standard weights
            db.x("UPDATE score_versions SET active=0 WHERE user_id=?", (user["id"],))
            return {"ok": True}
        if not db.q("SELECT id FROM score_versions WHERE id=? AND user_id=?", (vid, user["id"]), one=True):
            raise HTTPException(404, "Version not found.")
        db.x("UPDATE score_versions SET active=0 WHERE user_id=?", (user["id"],))
        db.update("score_versions", vid, active=1)
        return {"ok": True}

    # ------------------------------------------------------------------ performance
    @app.get("/api/clips/{cid}/performance")
    def clip_perf(cid: int, user=Depends(current_user)):
        own_clip(cid, user)
        return db.q("SELECT * FROM performance WHERE clip_id=? ORDER BY recorded DESC", (cid,))

    @app.post("/api/clips/{cid}/performance")
    async def add_perf(cid: int, request: Request, user=Depends(current_user)):
        c = own_clip(cid, user)
        try:
            pid = intel.record_performance(user["id"], c, await request.json())
        except ValueError as e:
            raise HTTPException(400, str(e))
        return db.q("SELECT * FROM performance WHERE id=?", (pid,), one=True)

    @app.delete("/api/performance/{pid}")
    def del_perf(pid: int, user=Depends(current_user)):
        db.x("DELETE FROM performance WHERE id=? AND user_id=?", (pid, user["id"]))
        return {"ok": True}

    @app.get("/api/performance")
    def all_perf(user=Depends(current_user)):
        rows = intel.latest_performance(user["id"])
        titles = {c["id"]: c for c in db.q("SELECT c.id, c.title, c.score, c.judge FROM clips c JOIN projects p ON p.id=c.project_id "
                                             "WHERE p.user_id=?", (user["id"],))}
        out = []
        for r in rows:
            c = titles.get(r["clip_id"]) or {}
            out.append({**r, "title": c.get("title"), "score": c.get("score")})
        totals = {"views": sum(r["views"] or 0 for r in rows), "likes": sum(r["likes"] or 0 for r in rows),
                  "earnings": round(sum(r["earnings"] or 0 for r in rows), 2), "records": len(rows)}
        return {"records": out, "totals": totals}

    # ------------------------------------------------------------------ campaigns: brief, match, submissions, earnings
    @app.post("/api/campaigns/analyse")
    async def analyse(request: Request, user=Depends(current_user)):
        b = await request.json()
        text = str(b.get("text") or "")[:20000]
        if len(text.strip()) < 20:
            raise HTTPException(400, "Paste the campaign brief (the rules and payout text) first.")
        return campaigns.analyse_brief(text)

    @app.post("/api/campaigns/{cid}/analyse")
    def analyse_saved(cid: int, user=Depends(current_user)):
        c = own_campaign(cid, user)
        if not (c["brief"] or "").strip():
            raise HTTPException(400, "This campaign has no brief saved. Paste it into the Brief box first.")
        a = campaigns.analyse_brief(c["brief"])
        db.update("campaigns", cid, analysis=json.dumps(a))
        return a

    @app.get("/api/campaigns/{cid}/matches")
    def matches(cid: int, limit: int = 30, user=Depends(current_user)):
        camp = own_campaign(cid, user)
        rows = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.status='ready' "
                    "AND (c.decision IS NULL OR c.decision='approved') ORDER BY c.created DESC LIMIT 300", (user["id"],))
        out = []
        for c in rows:
            m = campaigns.match(c, camp)
            out.append({"clip_id": c["id"], "title": c["title"], "score": c["score"], "duration": c["t1"] - c["t0"],
                        "has_thumb": bool(c["thumb"]), "version": c["version"], "match": m})
        out.sort(key=lambda x: -x["match"]["score"])
        return out[:max(1, min(limit, 100))]

    @app.get("/api/clips/{cid}/match/{camp_id}")
    def clip_match(cid: int, camp_id: int, user=Depends(current_user)):
        return campaigns.match(own_clip(cid, user), own_campaign(camp_id, user))

    @app.get("/api/submissions")
    def submissions(campaign_id: int = 0, user=Depends(current_user)):
        q = "SELECT s.*, c.title AS ctitle FROM submissions s LEFT JOIN clips c ON c.id=s.clip_id WHERE s.user_id=?"
        args = [user["id"]]
        if campaign_id:
            q += " AND s.campaign_id=?"
            args.append(campaign_id)
        camps = {c["id"]: c for c in db.q("SELECT * FROM campaigns WHERE user_id=?", (user["id"],))}
        now = time.time()
        return [{**campaigns.submission_json(r, camps.get(r["campaign_id"]), now), "clip_title": r["ctitle"],
                 "campaign": (camps.get(r["campaign_id"]) or {}).get("name")}
                for r in db.q(q + " ORDER BY s.id DESC", args)]

    @app.post("/api/campaigns/{cid}/submissions")
    async def add_submission(cid: int, request: Request, user=Depends(current_user)):
        camp = own_campaign(cid, user)
        b = await request.json()
        clip_id = b.get("clip_id")
        if clip_id:
            own_clip(int(clip_id), user)
        plat = b.get("platform") if b.get("platform") in ("tiktok", "youtube", "instagram") else None
        url = str(b.get("post_url") or "").strip()[:500]
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "The post link should start with https://")
        if clip_id and db.q("SELECT id FROM submissions WHERE campaign_id=? AND clip_id=? AND platform IS ?",
                            (cid, int(clip_id), plat), one=True):
            raise HTTPException(409, "This clip is already tracked for this campaign on that platform.")
        sid = db.x("INSERT INTO submissions(user_id, campaign_id, clip_id, platform, post_url, status, created) VALUES(?,?,?,?,?,?,?)",
                   (user["id"], cid, int(clip_id) if clip_id else None, plat, url or None, "planned", time.time()))
        if b.get("posted"):
            campaigns.mark_posted(sid, camp)
        return campaigns.submission_json(db.q("SELECT * FROM submissions WHERE id=?", (sid,), one=True), camp)

    @app.get("/api/cr-autosubmit")
    def cr_autosubmit_state(user=Depends(current_user)):
        st = db.get_settings(user["id"])
        return {"url": st.get("cr_fire_url") or "", "token_set": bool(st.get("cr_fire_token")),
                "on": st.get("cr_auto_submit") != "off", "ready": crsubmit.fire_ready(st),
                "handed_over": db.q("SELECT COUNT(*) AS n FROM submissions WHERE user_id=? AND auto_asked IS NOT NULL",
                                    (user["id"],), one=True)["n"]}

    @app.post("/api/cr-autosubmit/test")
    async def cr_autosubmit_test(user=Depends(current_user)):
        st = db.get_settings(user["id"])
        if not crsubmit.fire_ready(st):
            raise HTTPException(400, "Paste the address and the token first (and make sure it's switched on).")
        ok, msg = await asyncio.to_thread(crsubmit.fire, st, "ClipForge test: the Content Rewards connection works. "
                                          "Don't submit anything. Reply in the thread with one line saying the test arrived.")
        if not ok:
            raise HTTPException(400, msg)
        return {"ok": True, "message": msg}

    @app.patch("/api/submissions/{sid}")
    async def patch_submission(sid: int, request: Request, user=Depends(current_user)):
        r = db.q("SELECT * FROM submissions WHERE id=? AND user_id=?", (sid, user["id"]), one=True)
        if not r:
            raise HTTPException(404, "Submission not found.")
        camp = own_campaign(r["campaign_id"], user)
        b = await request.json()
        f = {}
        if "post_url" in b:
            url = str(b.get("post_url") or "").strip()[:500]
            if url and not url.startswith(("http://", "https://")):
                raise HTTPException(400, "The post link should start with https://")
            f["post_url"] = url or None
        for k, cast in (("views", int), ("earnings", float)):
            if k in b:
                try:
                    f[k] = None if b[k] in (None, "") else max(0, cast(b[k]))
                except (TypeError, ValueError):
                    raise HTTPException(400, f"{k.capitalize()} must be a number.")
        if "note" in b:
            f["note"] = str(b.get("note") or "")[:300]
        if "platform" in b:
            f["platform"] = b["platform"] if b["platform"] in ("tiktok", "youtube", "instagram") else None
        st, fresh = b.get("status"), False
        if st:
            if st not in campaigns.STATUSES:
                raise HTTPException(400, "Unknown status.")
            if st == "posted" and r["status"] in ("planned", "posted"):
                if f:
                    db.update("submissions", sid, **f)
                campaigns.mark_posted(sid, camp)
                f = {}
            elif st == "submitted":
                f.update(status=st, submitted_at=time.time())
                fresh = r["status"] in ("planned", "posted")
            elif st == "paid":
                f.update(status=st, paid_at=time.time())
            else:
                f["status"] = st
        if f:
            db.update("submissions", sid, **f)
        if fresh:
            import alerts
            alerts.submitted(sid)
        return campaigns.submission_json(db.q("SELECT * FROM submissions WHERE id=?", (sid,), one=True), camp)

    @app.delete("/api/submissions/{sid}")
    def del_submission(sid: int, user=Depends(current_user)):
        db.x("DELETE FROM submissions WHERE id=? AND user_id=?", (sid, user["id"]))
        return {"ok": True}

    @app.get("/api/earnings")
    def earnings(user=Depends(current_user)):
        return campaigns.earnings(user["id"])

    # ------------------------------------------------------------------ publishing jobs and modes
    @app.get("/api/publishing")
    def publishing_state(user=Depends(current_user)):
        st = db.get_settings(user["id"])
        jobs = db.q("SELECT pb.*, c.title FROM publishes pb LEFT JOIN clips c ON c.id=pb.clip_id WHERE pb.user_id=? "
                    "ORDER BY pb.id DESC LIMIT 100", (user["id"],))
        keep = ("id", "clip_id", "platform", "status", "url", "message", "created", "attempts", "max_attempts", "next_try",
                "stage", "mode", "updated", "title")
        return {"mode": publishing.mode(st), "modes": publishing.MODES, "gates": publishing.auto_gates(user["id"], st),
                "would_post": [{"clip_id": c["id"], "title": c["title"], "platform": p}
                               for c, p in publishing.auto_candidates(user["id"], st)],
                "jobs": [{k: j.get(k) for k in keep} for j in jobs],
                "platforms": [{"key": k, "label": v["label"], "connected": bool(db.get_connection(user["id"], k)),
                               "upload": True} for k, v in publish.PLATFORMS.items()] +
                             [{"key": "instagram", "label": "Instagram", "connected": False, "upload": False,
                               "note": publishing.INSTAGRAM_NOTE}],
                "schedule": publishing.schedule_state(user["id"], st),
                "daily": publishing.daily_state(user["id"], st),
                "settings": {k: st.get(k, "") for k in ("auto_min_outcomes", "auto_min_score",
                                                        "auto_yt_privacy", "auto_tt_privacy", "daily_posts",
                                                        "post_from", "post_until")}}

    # ------------------------------------------------------------------ the hours of the week when clips may post
    @app.get("/api/post-times")
    def post_times(user=Depends(current_user)):
        import posttimes
        return posttimes.state(user["id"])

    @app.put("/api/post-times")
    async def post_times_save(request: Request, user=Depends(current_user)):
        """{hours: {"mon": [3, 6, ...], ...}, on: true}: either or both."""
        import posttimes
        b = await request.json()
        try:
            posttimes.save(user["id"], b.get("hours"), b.get("on"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return posttimes.state(user["id"])

    # ------------------------------------------------------------------ clips you picked, posted at set times
    @app.get("/api/schedule")
    def schedule_list(user=Depends(current_user)):
        import postplan
        return postplan.listing(user["id"])

    @app.post("/api/schedule")
    async def schedule_add(request: Request, user=Depends(current_user)):
        """{clip_ids: [...], privacy, preview}: with preview, only says which times each clip would get."""
        import postplan
        b = await request.json()
        ids = b.get("clip_ids") or []
        if not isinstance(ids, list) or not ids:
            raise HTTPException(400, "Pick at least one clip.")
        if b.get("preview"):
            return postplan.plan(user["id"], ids[:100])
        try:
            return postplan.add(user["id"], ids[:100], str(b.get("privacy") or "public"))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/schedule/redo")
    async def schedule_redo(request: Request, user=Depends(current_user)):
        """{clip_ids, privacy}: render each clip again and post the new version once its old post is deleted."""
        import postplan
        b = await request.json()
        ids = b.get("clip_ids") or []
        if not isinstance(ids, list) or not ids:
            raise HTTPException(400, "Pick at least one clip.")
        try:
            return postplan.redo(user["id"], ids[:100], str(b.get("privacy") or "public"))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.put("/api/schedule/{sid}")
    async def schedule_move(sid: int, request: Request, user=Depends(current_user)):
        """{at: epoch seconds}: change a waiting clip's posting time."""
        import postplan
        b = await request.json()
        try:
            postplan.move(user["id"], sid, b.get("at"))
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/schedule/{sid}/now")
    def schedule_now(sid: int, user=Depends(current_user)):
        import postplan
        try:
            return {"ok": True, "job_id": postplan.post_now(user["id"], sid)}
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/schedule/{sid}")
    def schedule_cancel(sid: int, user=Depends(current_user)):
        import postplan
        try:
            postplan.cancel(user["id"], sid)
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    # ------------------------------------------------------------------ top clips posted to YouTube by themselves
    @app.get("/api/autopost")
    def autopost_state(user=Depends(current_user)):
        import autopost
        import triage
        return {**autopost.status(user["id"]), "recent": autopost.recent(user["id"]), "triage": triage.state(user["id"])}

    @app.post("/api/clips/{cid}/autopost-keep")
    async def autopost_keep(cid: int, request: Request, user=Depends(current_user)):
        c = db.get_clip(cid, user["id"])
        if not c:
            raise HTTPException(404, "Clip not found.")
        b = await request.json()
        db.update("clips", cid, auto_keep=1 if b.get("keep", True) else 0)
        return {"ok": True}

    # ------------------------------------------------------------------ post by hand (TikTok / Instagram)
    @app.get("/api/handpost")
    def handpost_list(done: int = 0, user=Depends(current_user)):
        return {"items": handpost.items(user["id"], include_done=bool(done))}

    @app.post("/api/handpost/{cid}")
    async def handpost_mark(cid: int, request: Request, user=Depends(current_user)):
        b = await request.json()
        try:
            handpost.mark(user["id"], cid, b.get("platform"), b.get("action") or "posted", b.get("url") or "")
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    # ------------------------------------------------------------------ phone alerts (Bark on iPhone, or ntfy)
    @app.get("/api/alerts")
    def alerts_state(user=Depends(current_user)):
        return alerts.state(user["id"])

    @app.post("/api/alerts/test")
    async def alerts_test(user=Depends(current_user)):
        ok, err = await asyncio.to_thread(alerts.push, user["id"], "ClipForge test alert",
                                          "Phone alerts work. You'll get one for new clips to review, posts and anything that goes wrong.",
                                          "", ["white_check_mark"], 3, None, True)
        if not ok:
            raise HTTPException(502, err)
        return {"ok": True}

    @app.post("/api/alerts/send")
    async def alerts_send(request: Request, user=Depends(current_user)):
        """One alert with its own words, for Claude's daily look at new Content Rewards campaigns. The Bark key stays
        in ClipForge: the caller only gives the text and the page the alert opens."""
        b = await request.json()
        title, message, url = (str(b.get(k) or "").strip() for k in ("title", "message", "url"))
        if not title or not message:
            raise HTTPException(400, "An alert needs a title and a message.")
        if url and not url.startswith("https://"):
            raise HTTPException(400, "The link has to start with https://")
        ok, err = await asyncio.to_thread(alerts.push, user["id"], title, message, url, ["moneybag"], 3, None, True)
        if not ok:
            raise HTTPException(502, err)
        return {"ok": True}

    @app.post("/api/alerts/bark")
    async def alerts_bark(request: Request, user=Depends(current_user)):
        b = await request.json()
        try:
            ok, err = await asyncio.to_thread(alerts.connect_bark, user["id"], b.get("url") or "")
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not ok:
            raise HTTPException(502, err)
        return alerts.state(user["id"])

    @app.delete("/api/alerts/bark")
    def alerts_bark_off(user=Depends(current_user)):
        alerts.disconnect_bark(user["id"])
        return alerts.state(user["id"])

    @app.post("/api/alerts/new-topic")
    def alerts_new_topic(user=Depends(current_user)):
        db.set_setting(user["id"], "ntfy_topic", alerts.new_topic())
        return alerts.state(user["id"])

    # ------------------------------------------------------------------ TikTok through Buffer (bufferpost.py)
    @app.get("/api/tiktok-buffer")
    def tiktok_buffer(user=Depends(current_user)):
        import bufferpost
        return bufferpost.state(user["id"])

    @app.post("/api/tiktok-buffer")
    async def tiktok_buffer_connect(request: Request, user=Depends(current_user)):
        """Connect with a Buffer key, or check the saved one again when no key is sent."""
        import bufferpost
        import publish
        import requests
        b = await request.json()
        try:
            r = await asyncio.to_thread(bufferpost.connect, user["id"], str(b.get("key") or ""), b.get("channel") or None)
        except publish.PublishError as e:
            raise HTTPException(400, str(e))
        except (publish.TryLater, requests.RequestException):
            raise HTTPException(502, "Couldn't reach Buffer. Check your internet connection and try again.")
        return {**bufferpost.state(user["id"]), **{k: v for k, v in r.items() if k == "choose"}}

    @app.post("/api/publishes/{jid}/retry")
    def retry(jid: int, user=Depends(current_user)):
        j = db.q("SELECT * FROM publishes WHERE id=? AND user_id=?", (jid, user["id"]), one=True)
        if not j:
            raise HTTPException(404, "Job not found.")
        try:
            publishing.retry_now(j)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/publishes/{jid}/cancel")
    def cancel(jid: int, user=Depends(current_user)):
        j = db.q("SELECT * FROM publishes WHERE id=? AND user_id=?", (jid, user["id"]), one=True)
        if not j:
            raise HTTPException(404, "Job not found.")
        if j["status"] != "retrying":
            raise HTTPException(400, "Only a job waiting to try again can be cancelled.")
        db.update("publishes", jid, status="cancelled", next_try=None, message="Cancelled by you")
        return {"ok": True}


def register_live(app, current_user, data_dir):
    import re
    import secrets
    from pathlib import Path

    import live

    db.x("UPDATE live_sessions SET state='stopped', message='Stopped when ClipForge closed.' WHERE state IN ('starting','live')")
    PLATFORM_PAGE = re.compile(r"(youtube\.com|youtu\.be|twitch\.tv|kick\.com|tiktok\.com|instagram\.com)/", re.I)

    def sess_json(r):
        out = {**{k: r.get(k) for k in ("id", "kind", "source", "creator_id", "threshold", "state", "message", "clips", "created",
                                         "updated", "title", "watched", "cuts")}, "running": live.running(r["id"])}
        if r.get("creator_id"):
            c = db.q("SELECT name, handle FROM creators WHERE id=?", (r["creator_id"],), one=True)
            out["creator"] = (c or {}).get("name") or (c or {}).get("handle")
        return out

    @app.get("/api/live")
    def live_list(user=Depends(current_user)):
        return [sess_json(r) for r in db.q("SELECT * FROM live_sessions WHERE user_id=? ORDER BY id DESC LIMIT 20", (user["id"],))]

    @app.post("/api/live")
    async def live_start(request: Request, user=Depends(current_user)):
        b = await request.json()
        kind = b.get("kind")
        source = str(b.get("source") or "").strip()
        cid = b.get("creator_id")
        if cid:
            cr = db.q("SELECT * FROM creators WHERE id=? AND user_id=?", (int(cid), user["id"]), one=True)
            if not cr:
                raise HTTPException(404, "Creator not found.")
        if kind == "creator":            # watch a creator's live stream (livewatch.py): only short pieces are kept
            if not cid:
                raise HTTPException(400, "Pick whose stream to watch.")
            import livewatch
            livewatch._paused.discard(int(cid))
            st = db.get_settings(user["id"])
            sid = livewatch.ensure({**cr, "status": "active", "auto": 1}, {**st, "live_watch": "1"}, force=True)
            if not sid:
                raise HTTPException(400, f"{cr['name'] or cr['handle']} isn't live right now. ClipForge starts watching by "
                                         "itself as soon as they go live.")
            return sess_json(db.q("SELECT * FROM live_sessions WHERE id=?", (sid,), one=True))
        if kind == "file":
            p = Path(source).expanduser()
            if not p.is_file():
                raise HTTPException(400, "That file doesn't exist. Use the full path of the recording OBS is writing.")
            source = str(p)
        elif kind == "url":
            if not re.match(r"^(https?|rtmps?|srt)://", source, re.I):
                raise HTTPException(400, "Paste a stream address starting with https://, rtmp:// or srt://.")
            if PLATFORM_PAGE.search(source):
                raise HTTPException(400, "That is a platform page, not a stream address you control. ClipForge doesn't pull video "
                                         "out of YouTube, Twitch or Kick pages. Use OBS → ClipForge instead.")
        elif kind == "rtmp_listen":
            source = f"rtmp://127.0.0.1:{int(b.get('port') or 1935)}/live/{secrets.token_hex(6)}"
        else:
            raise HTTPException(400, "Pick where the live feed comes from.")
        try:
            thr = int(max(40, min(95, float(b.get("threshold") or 65))))
        except (TypeError, ValueError):
            thr = 65
        if sum(1 for r in db.q("SELECT id FROM live_sessions WHERE user_id=? AND state IN ('starting','live')", (user["id"],))
               if live.running(r["id"])) >= 2:
            raise HTTPException(400, "Two live sessions are already running. Stop one first.")
        sid = live.start(user["id"], kind, source, int(cid) if cid else None, thr, data_dir)
        return sess_json(db.q("SELECT * FROM live_sessions WHERE id=?", (sid,), one=True))

    @app.post("/api/live/{sid}/stop")
    def live_stop(sid: int, user=Depends(current_user)):
        r = db.q("SELECT * FROM live_sessions WHERE id=? AND user_id=?", (sid, user["id"]), one=True)
        if not r:
            raise HTTPException(404, "Session not found.")
        import livewatch
        livewatch.stop_by_you(sid)
        if not live.stop(sid):
            db.update("live_sessions", sid, state="stopped")
        return {"ok": True}
