#!/usr/bin/env python3
"""ClipForge - local clip studio. Run this file (or double-click start.bat / start.command)."""
import asyncio
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path


def _already_running(host, port):
    """True if another ClipForge (or anything else) already listens on this port. Checked before anything else starts,
    so a second copy opened while the first is still starting or busy never touches the database or starts its own
    monitors; it just leaves the running one alone."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        s.close()


if __name__ == "__main__" and _already_running(os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8765"))):
    print(f"\n  ClipForge is already running at http://localhost:{os.environ.get('PORT', '8765')}\n", flush=True)
    sys.exit(0)

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import api2
import api3
import api4
import autopost
import autoupdate
import bufferpost
import captions
import clip_profiles
import db
import engine
import footage
import monitor
import orchestrator
import pipeline
import publish
import rising
import publishing
import storage
import rules
import trimlearn
import wideview
import updater

HERE = Path(__file__).parent


def _load_env_file(path):
    """Read KEY=value lines from .env (if present) without overriding variables that are already set."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file(HERE / ".env")
DATA = Path(os.environ.get("CLIPFORGE_DATA", HERE / "data")).resolve()
PORT = int(os.environ.get("PORT", "8765"))
HOST = os.environ.get("HOST", "127.0.0.1")
DATA.mkdir(parents=True, exist_ok=True)
db.init(DATA / "clipforge.db")
storage.init(DATA)
storage.be_gentle()          # low priority before any worker starts, so every helper inherits it
autoupdate.init(DATA, PORT)
pipeline.init(DATA)
wideview.init(DATA)
import livewatch  # noqa: E402
livewatch.init(DATA)

def _refresh_downloader():
    """YouTube changes often; keep the downloader current (at most once a day, in the background)."""
    stamp = DATA / "ytdlp_checked"
    try:
        if stamp.exists() and time.time() - stamp.stat().st_mtime < 86400:
            return
        subprocess.run([sys.executable, "-m", "pip", "install", "-U", "--quiet", "yt-dlp[default]"],
                       capture_output=True, timeout=240)
    except Exception:
        pass
    try:
        stamp.touch()
    except Exception:
        pass


threading.Thread(target=_refresh_downloader, daemon=True).start()
if not os.environ.get("CLIPFORGE_NO_MONITOR"):
    monitor.start()
    import captionkit  # noqa: E402
    captionkit.start()             # animated captions and exact word times: downloaded by themselves, once
    import groups  # noqa: E402
    groups.start_backfill()        # release dates for pasted links already in the Review Queue

app = FastAPI(title="ClipForge", docs_url=None, redoc_url=None)
app.add_middleware(autoupdate.Activity)
_oauth_states = {}

SECRET_KEYS = set(db.SECRET_SETTINGS)
SETTING_KEYS = {"yt_client_id", "yt_client_secret", "tt_client_key", "tt_client_secret",
                "whisper_model", "english_words", "ollama_model", "builtin_ai", "anthropic_api_key", "claude_writer", "claude_plan", "public_url", "trends_geo", "update_repo", "update_token", "auto_update",
                "twitch_client_id", "twitch_client_secret", "kick_client_id", "kick_client_secret", "yt_api_key", "scan_hour", "scan_every", "keep_awake", "min_stream_minutes", "clip_since", "link_import_adhoc",
                # clip production defaults
                "clip_min_sec", "clip_max_sec", "cap_style_default", "cap_size_default", "judge_min_score", "edit_style", "caption_timing", "caption_motion",
                "max_daily_clips", "ranker_min_outcomes", "ranker_auto",
                # publishing modes (automatic posting stays off until switched on and every gate passes)
                "publish_mode", "auto_min_outcomes", "auto_min_score", "auto_yt_privacy", "auto_tt_privacy",
                "daily_posts", "post_from", "post_until", "cr_fire_url", "cr_fire_token", "cr_auto_submit", "phone_alerts", "phone_alerts_all", "ntfy_server", "phone_app",
                # stream-first analysis (see orchestrator.config for what each one does)
                "ingest_mode", "allow_fallback", "section_len", "section_overlap", "section_workers", "stage1_model",
                "stage2_model", "quality_threshold", "ctx_before", "ctx_after", "frame_every", "visual_check",
                "vision_model", "max_height", "project_workers", "stage2_pool", "section_workers", "stage2_workers", "max_clips_per_stream",
                # watching creators live (see livewatch.py)
                "live_watch", "live_buffer_min", "live_watch_bar",
                # storage and speed (see storage.py)
                *storage.KEYS,
                # top clips posted to YouTube Shorts by themselves (see autopost.py)
                *autopost.KEYS, "tt_auto",
                # finding trending streamers (see rising.py)
                *rising.KEYS,
                # clips you picked or approved, posted at your posting times (see postplan.py)
                "sched_approved", "sched_privacy"}


# ------------------------------------------------------------ auth

def current_user(request: Request):
    tok = request.cookies.get("cf_session")
    u = db.user_for_session(tok) if tok else None
    if not u:
        raise HTTPException(401, "Please log in.")
    return u


def _login(resp: Response, user_id):
    resp.set_cookie("cf_session", db.create_session(user_id), httponly=True, samesite="lax",
                    max_age=60 * 60 * 24 * 90)


@app.get("/api/me")
def me(request: Request):
    tok = request.cookies.get("cf_session")
    u = db.user_for_session(tok) if tok else None
    return {"user": {"username": u["username"]} if u else None, "first_run": db.user_count() == 0,
            "version": updater.current_version()}


@app.post("/api/signup")
async def signup(request: Request, resp: Response):
    body = await request.json()
    name, pw = (body.get("username") or "").strip(), body.get("password") or ""
    if db.user_count() > 0 and os.environ.get("ALLOW_SIGNUP") != "1":
        raise HTTPException(403, "An account already exists. Log in instead.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", name):
        raise HTTPException(400, "Username must be 3-32 letters, numbers, dots, dashes or underscores.")
    if len(pw) < 8:
        raise HTTPException(400, "Password must be at least 8 characters.")
    if db.q("SELECT id FROM users WHERE username=?", (name,), one=True):
        raise HTTPException(400, "That username is taken.")
    uid = db.create_user(name, pw)
    _login(resp, uid)
    return {"ok": True}


@app.post("/api/login")
async def login(request: Request, resp: Response):
    body = await request.json()
    u = db.verify_user((body.get("username") or "").strip(), body.get("password") or "")
    if not u:
        raise HTTPException(400, "Wrong username or password.")
    _login(resp, u["id"])
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, resp: Response):
    tok = request.cookies.get("cf_session")
    if tok:
        db.delete_session(tok)
    resp.delete_cookie("cf_session")
    return {"ok": True}


# ------------------------------------------------------------ health / settings

@app.get("/api/health")
def health(user=Depends(current_user)):
    try:
        engine.ffmpeg()
        ff = True
        caps = engine.has_filter("ass")
    except Exception:
        ff, caps = False, False
    dm, dev = engine.default_model()
    return {"ffmpeg": ff, "captions": caps, "default_model": dm, "device": dev, "port": PORT}


@app.get("/api/settings")
def get_settings(user=Depends(current_user)):
    s = db.get_settings(user["id"])
    out = {k: ("" if k in SECRET_KEYS else s.get(k, "")) for k in SETTING_KEYS}
    out["secrets_set"] = {k: bool(s.get(k)) for k in SECRET_KEYS}
    out["update_repo"] = s.get("update_repo") or updater.default_repo()
    out["redirects"] = {p: publish.redirect_uri(s, p, PORT) for p in publish.PLATFORMS}
    return out


@app.get("/api/storage")
async def storage_usage(user=Depends(current_user)):
    return {**await asyncio.to_thread(storage.usage), "settings": storage.settings()}


@app.post("/api/storage/tidy")
async def storage_tidy(user=Depends(current_user)):
    r = await asyncio.to_thread(storage.tidy, True)
    return {**r, **await asyncio.to_thread(storage.usage)}


@app.put("/api/settings")
async def put_settings(request: Request, user=Depends(current_user)):
    body = await request.json()
    for k, v in body.items():
        if k not in SETTING_KEYS or not isinstance(v, str):
            continue
        if k in SECRET_KEYS and not v.strip():
            continue  # blank = keep the stored secret
        before = db.get_settings(user["id"]) if k == "top_auto" else {}
        db.set_setting(user["id"], k, v.strip())
        if k == "top_auto" and v.strip() != before.get("top_auto"):
            if v.strip() != "1":
                db.set_setting(user["id"], "top_auto_paused", str(int(time.time())))
            elif time.time() - float(before.get("top_auto_paused") or 0) > autopost.PAUSE or not float(before.get("top_auto_since") or 0):
                # only clips made from now on, never the backlog (a short pause carries on where it was)
                db.set_setting(user["id"], "top_auto_since", str(int(time.time())))
    return {"ok": True}


# ------------------------------------------------------------ helpers for trimming

def _transcript(pid):
    try:
        return json.loads((pipeline.project_dir(pid) / "transcript.json").read_text())
    except Exception:
        return []


def _analyzed(p):
    """The part of the source video that was transcribed (captions and edits can only reach inside it)."""
    a0, a1 = p.get("a0"), p.get("a1")
    return (a0 if a0 is not None else 0.0), (a1 if a1 is not None else (p.get("duration") or 0.0))


def _snap(words, t0, t1):
    """If a cut lands in the middle of a word, move it to the edge of that word."""
    for w in words:
        if w["s"] < t0 < w["e"]:
            t0 = w["s"]
        if w["s"] < t1 < w["e"]:
            t1 = w["e"]
    return t0, t1


# ------------------------------------------------------------ projects

def _project_json(p, with_clips=False):
    out = {k: p[k] for k in ("id", "title", "source", "kind", "status", "progress", "message",
                             "duration", "error", "created")}
    out["opts"] = json.loads(p["options"] or "{}")
    out["creator_id"], out["creator_name"], out["platform"] = p.get("creator_id"), p.get("creator_name"), p.get("platform")
    out["campaign_id"], out["stream_id"], out["profile_id"] = p.get("campaign_id"), p.get("stream_id"), p.get("profile_id")
    out["has_thumb"] = bool(p["thumb"])
    out["analyzed"] = list(_analyzed(p))
    out["timings"] = json.loads(p["timings"]) if p.get("timings") else None
    out["stage"] = p.get("stage")
    out["mode"] = (json.loads(p.get("ingest") or "{}")).get("mode") or ("full_download" if p.get("src_path") else None)
    clips = db.clips_for(p["id"])
    out["clip_count"] = len(clips)
    out["top_score"] = max([c["score"] or 0 for c in clips], default=None)
    if with_clips:
        out["clips"] = [_clip_json(c) for c in clips]
    return out


def _clip_json(c):
    return {"id": c["id"], "idx": c["idx"], "start": c["t0"], "end": c["t1"], "duration": c["t1"] - c["t0"],
            "title": c["title"], "score": c["score"], "subs": json.loads(c["subs"] or "{}"),
            "reasons": json.loads(c["reasons"] or "[]"), "transcript": c["transcript"], "layout": c["layout"],
            "captions": bool(c["captions"]), "status": c["status"], "error": c["error"],
            "version": c["version"], "has_thumb": bool(c["thumb"]), "w": c.get("w"), "h": c.get("h"),
            "used": c.get("used"), "cap": json.loads(c["cap"]) if c.get("cap") else None,
            "cards": json.loads(c["cards"]) if c.get("cards") else [], "decision": c.get("decision"),
            "qa": c.get("qa"), "checks": json.loads(c["checks"]) if c.get("checks") else [],
            "wm": json.loads(c["wm"]) if c.get("wm") else None, "cap_pos": c.get("cap_pos"),
            "project_id": c.get("project_id"), "judge": _jload(c.get("judge")), "qc": _jload(c.get("qc")),
            "cap_style": c.get("cap_style") or "bold", "cap_size": c.get("cap_size"), "dead_air": bool(c.get("dead_air")),
            "jumpcut": _jload(c.get("jumpcut")), "cleared": bool(c.get("cleared")), "cleared_why": c.get("cleared_why"),
            "edit": _jload(c.get("edit"))}


def _jload(s):
    try:
        return json.loads(s) if s else None
    except Exception:
        return None


def _clean_opts(o):
    def num(k, lo, hi, default):
        try:
            return max(lo, min(hi, float(o.get(k) or default)))
        except (TypeError, ValueError):
            return default
    layout = o.get("layout") if o.get("layout") in engine.LAYOUTS else "auto"      # every clip is 9:16 vertical
    return {"target": num("target", 15, 90, 30), "count": int(num("count", 0, 20, 0)), "layout": layout,
            "captions": bool(o.get("captions", True)), "range_start": num("range_start", 0, 86400, 0),
            "range_end": num("range_end", 0, 86400, 0), "language": (o.get("language") or "")[:8],
            "brief": str(o.get("brief") or "").strip()[:1500], "cards": bool(o.get("cards", True)),
            "cap_style": o.get("cap_style") if o.get("cap_style") in engine.CAPTION_STYLES else None,
            "cap_size": int(num("cap_size", 50, 160, 100)) if o.get("cap_size") else None,
            "dead_air": bool(o.get("dead_air", True)), "clip_profile": clip_profiles.clean(o.get("clip_profile"))}


def _with_context(user, body, opts):
    """Add the chosen campaign / instruction profile (if any) to a new project's settings."""
    camp = db.q("SELECT * FROM campaigns WHERE id=? AND user_id=?", (body.get("campaign_id"), user["id"]), one=True) \
        if str(body.get("campaign_id") or "").isdigit() else None
    prof = db.q("SELECT * FROM profiles WHERE id=? AND user_id=?", (body.get("profile_id"), user["id"]), one=True) \
        if str(body.get("profile_id") or "").isdigit() else None
    if not camp and not prof:
        return opts, None, None
    ctx = {"user_id": user["id"], "creator": None, "campaign": camp, "profile": prof or (
        db.q("SELECT * FROM profiles WHERE id=? AND user_id=?", (camp.get("profile_id"), user["id"]), one=True)
        if camp and camp.get("profile_id") else None), "extra": ""}
    return rules.project_options(user["id"], ctx, opts.get("brief", ""), base=opts), (camp or {}).get("id"), \
        (ctx["profile"] or {}).get("id")


def _clean_cards(raw, limit=120.0):
    """On-screen text cards: [{text, start, end}] in seconds from the start of the clip."""
    out = []
    for c in (raw if isinstance(raw, list) else [])[:8]:
        try:
            text = re.sub(r"\s+", " ", str(c.get("text", ""))).strip()[:90]
            s0 = max(0.0, float(c.get("start", 0)))
            s1 = min(float(c.get("end", 0)), limit)
        except (TypeError, ValueError, AttributeError):
            continue
        if text and s1 - s0 >= 0.5:
            out.append({"text": text, "start": round(s0, 2), "end": round(s1, 2)})
    return out


@app.get("/api/projects")
def list_projects(user=Depends(current_user)):
    rows = db.q("SELECT * FROM projects WHERE user_id=? ORDER BY id DESC", (user["id"],))
    return [_project_json(p) for p in rows]


def _same_video(user_id, url):
    """A project already made from this video link (by you, or by creator monitoring), so it is never analysed twice."""
    import monitor
    key = monitor.video_key(url)
    if not key:
        return None
    return monitor._project_for(user_id, *key)


@app.post("/api/projects/url")
async def project_from_url(request: Request, user=Depends(current_user)):
    body = await request.json()
    url = (body.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "Paste a full link that starts with http:// or https://")
    import monitor
    opts = _clean_opts(body.get("options") or {})
    opts, camp_id, prof_id = _with_context(user, body, opts)
    with monitor.queue_lock:     # the same lock creator monitoring uses, so a stream is never started twice
        prior = _same_video(user["id"], url)
        if prior:        # this video was already analysed (or is being): open that one instead of doing it twice
            return {"id": prior["id"], "existing": True}
        pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created, "
                   "campaign_id, profile_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (user["id"], url, url, "url", "queued", 0, "Waiting to start…", json.dumps(opts), time.time(),
                    camp_id, prof_id))
    pipeline.submit(pipeline.run_project, pid)
    return {"id": pid}


@app.post("/api/projects/upload")
async def project_from_upload(file: UploadFile = File(...), options: str = Form("{}"), rights: str = Form(""),
                              campaign_id: str = Form(""), profile_id: str = Form(""), user=Depends(current_user)):
    try:
        opts = _clean_opts(json.loads(options))
    except ValueError:
        opts = _clean_opts({})
    opts, camp_id, prof_id = _with_context(user, {"campaign_id": campaign_id, "profile_id": profile_id}, opts)
    name = Path(file.filename or "video").name
    ext = Path(name).suffix.lower()
    if ext not in (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".flv", ".ts"):
        raise HTTPException(400, "Upload a video file (mp4, mov, mkv, webm…).")
    pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created, "
               "campaign_id, profile_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (user["id"], name, name, "file", "queued", 0, "Waiting to start…", json.dumps(opts), time.time(),
                camp_id, prof_id))
    pdir = pipeline.project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    dest = pdir / f"source{ext}"
    limit = float(os.environ.get("MAX_UPLOAD_GB", "25")) * 1e9
    written = 0
    with open(dest, "wb") as f:
        while chunk := file.file.read(1024 * 1024):
            written += len(chunk)
            if written > limit:
                break
            f.write(chunk)
    if written > limit:
        dest.unlink(missing_ok=True)
        db.x("DELETE FROM projects WHERE id=?", (pid,))
        raise HTTPException(413, f"That file is bigger than the {limit / 1e9:.0f} GB limit. Trim it first, or raise "
                                 "MAX_UPLOAD_GB in .env.")
    db.update("projects", pid, src_path=str(dest.relative_to(DATA)))
    pipeline.submit(pipeline.run_project, pid)
    return {"id": pid}


@app.get("/api/projects/{pid}")
def get_project(pid: int, user=Depends(current_user)):
    p = db.get_project(pid, user["id"])
    if not p:
        raise HTTPException(404, "Project not found.")
    return _project_json(p, with_clips=True)


@app.post("/api/projects/{pid}/retry")
def retry_project(pid: int, user=Depends(current_user)):
    p = db.get_project(pid, user["id"])
    if not p:
        raise HTTPException(404, "Project not found.")
    if p["status"] != "error":
        raise HTTPException(400, "Only failed projects can be retried.")
    db.update("projects", pid, status="queued", progress=0, message="Waiting to start…", error=None)
    pipeline.submit(pipeline.run_project, pid)
    return {"ok": True}


@app.delete("/api/projects/{pid}")
def delete_project(pid: int, user=Depends(current_user)):
    p = db.get_project(pid, user["id"])
    if not p:
        raise HTTPException(404, "Project not found.")
    if p["status"] not in ("done", "error"):
        # still working: stop it. The running step is interrupted and the project is thrown away.
        pipeline.cancel(pid)
        db.update("projects", pid, status="cancelling", message="Cancelling…")
        return {"ok": True, "cancelling": True}
    monitor.project_removed(pid)
    db.x("DELETE FROM feedback WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.x("DELETE FROM clip_versions WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.x("DELETE FROM publishes WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.x("DELETE FROM clips WHERE project_id=?", (pid,))
    db.x("DELETE FROM projects WHERE id=?", (pid,))
    pipeline.delete_project_files(pid)
    return {"ok": True}


# ------------------------------------------------------------ clips

@app.patch("/api/clips/{cid}")
async def patch_clip(cid: int, request: Request, user=Depends(current_user)):
    c = db.get_clip(cid, user["id"])
    if not c:
        raise HTTPException(404, "Clip not found.")
    body = await request.json()
    if "title" in body:
        db.update("clips", cid, title=str(body["title"])[:200])
    if isinstance(body.get("cap"), dict):
        try:
            prev = json.loads(c.get("cap") or "null") or {}
        except ValueError:
            prev = {}
        db.update("clips", cid, cap=json.dumps(captions.clean(body["cap"], prev)), mine=1)   # your words: the AI leaves this clip to you
    return {"ok": True}


@app.post("/api/clips/{cid}/captions")
def regenerate_captions(cid: int, user=Depends(current_user)):
    """Write a fresh set of captions for this clip (replaces the current ones)."""
    c = db.get_clip(cid, user["id"])
    if not c:
        raise HTTPException(404, "Clip not found.")
    pipeline.write_captions(cid, force=True)
    return {"cap": json.loads(db.get_clip(cid)["cap"] or "null")}


@app.post("/api/clips/{cid}/render")
async def rerender(cid: int, request: Request, user=Depends(current_user)):
    c = db.get_clip(cid, user["id"])
    if not c:
        raise HTTPException(404, "Clip not found.")
    if c["status"] in ("queued", "rendering"):
        raise HTTPException(400, "This clip is already rendering.")
    body = await request.json()
    db.update("clips", cid, mine=1, let_go=None, let_go_why=None)      # you're working on it: the AI leaves it to you
    p = db.get_project(c["project_id"])
    lo, hi = _analyzed(p)
    try:
        t0, t1 = float(body.get("start", c["t0"])), float(body.get("end", c["t1"]))
    except (TypeError, ValueError):
        raise HTTPException(400, "Start and end must be numbers of seconds.")
    t0, t1 = max(lo, t0), min(hi or t1, t1)               # only the analysed part has words for captions
    t0, t1 = _snap(_transcript(p["id"]), t0, t1)
    if t1 - t0 < 5:
        raise HTTPException(400, "Clips must be at least 5 seconds long.")
    if t1 - t0 > 180:
        raise HTTPException(400, "Clips can be at most 3 minutes long (the Shorts limit).")
    layout = body.get("layout") if body.get("layout") in engine.LAYOUTS else "auto"
    text = " ".join(w["w"] for w in _transcript(p["id"]) if w["s"] >= t0 - 0.05 and w["e"] <= t1 + 0.1)
    extra = {"transcript": text} if text else {}
    if "cards" in body:
        extra["cards"] = json.dumps(_clean_cards(body["cards"], t1 - t0 + 1))
    pipeline.snapshot_current(cid)          # keep the render you have now so you can go back to it
    if "wm" in body:
        wm = body["wm"]
        if wm is None or wm == "inherit":
            extra["wm"] = None
        elif isinstance(wm, dict) and wm.get("mode") == "off":
            extra["wm"] = json.dumps({"mode": "off"})
        elif isinstance(wm, dict) and wm.get("mode") == "on":
            if not db.q("SELECT id FROM watermarks WHERE id=? AND user_id=?", (wm.get("id"), user["id"]), one=True):
                raise HTTPException(400, "Pick one of your watermarks.")
            clean = {"mode": "on", "id": int(wm["id"])}
            if wm.get("pos") in rules.POSITIONS:
                clean["pos"] = wm["pos"]
            for k, lo, hi in (("size", 0.05, 0.9), ("opacity", 0.05, 1.0), ("start", 0, 3600), ("duration", 0, 3600)):
                if wm.get(k) not in (None, ""):
                    try:
                        clean[k] = max(lo, min(hi, float(wm[k])))
                    except (TypeError, ValueError):
                        pass
            extra["wm"] = json.dumps(clean)
    if "cap_pos" in body:
        try:
            extra["cap_pos"] = None if body["cap_pos"] in (None, "") else int(max(5, min(70, float(body["cap_pos"]))))
        except (TypeError, ValueError):
            raise HTTPException(400, "Caption position must be a number.")
    if "cap_style" in body:
        if body["cap_style"] not in engine.CAPTION_STYLES:
            raise HTTPException(400, "Caption style must be one of: " + ", ".join(engine.CAPTION_STYLES) + ".")
        extra["cap_style"] = body["cap_style"]
    if "cap_size" in body:
        try:
            extra["cap_size"] = None if body["cap_size"] in (None, "") else int(max(50, min(160, float(body["cap_size"]))))
        except (TypeError, ValueError):
            raise HTTPException(400, "Caption size must be a number.")
    if "dead_air" in body:
        extra["dead_air"] = 1 if body["dead_air"] else 0
    try:          # a hand trim: remembered so new clips can start and end the way you like
        trimlearn.record(c, t0, t1, user["id"])
    except Exception:
        traceback.print_exc()
    db.update("clips", cid, t0=t0, t1=t1, layout=layout, captions=1 if body.get("captions", True) else 0,
              status="queued", **extra)
    pipeline.submit(pipeline.render_clip_row, cid)
    return {"ok": True, "start": t0, "end": t1}


@app.post("/api/projects/{pid}/refind")
async def refind(pid: int, request: Request, user=Depends(current_user)):
    """Tell ClipForge what you are looking for and it looks again at the same video (no new download) and adds clips."""
    p = db.get_project(pid, user["id"])
    if not p:
        raise HTTPException(404, "Project not found.")
    if p["status"] not in ("done", "error"):
        raise HTTPException(400, "Wait for this project to finish first.")
    body = await request.json()
    keep = {k: v for k, v in _clean_opts({**json.loads(p["options"] or "{}"), **body}).items()
            if k in ("brief", "count", "target", "layout", "cards", "captions", "cap_style", "cap_size", "dead_air", "clip_profile")}
    ctx = rules.context_for_project(p)
    if ctx["campaign"] or ctx["profile"] or ctx["extra"]:      # the saved instructions stay; your note is added to them
        keep["brief"] = rules.brief_text(ctx, str(body.get("brief") or "").strip()[:1500])
    db.update("projects", pid, status="analyzing", progress=0.1, message="Looking again with your notes…", error=None)
    pipeline.submit(pipeline.run_refind, pid, keep)
    return {"ok": True}


@app.get("/api/clips/{cid}/context")
def clip_context(cid: int, before: float = 45, after: float = 45, user=Depends(current_user)):
    """The words around a clip, so you can see what is said just before and after it."""
    c = db.get_clip(cid, user["id"])
    if not c:
        raise HTTPException(404, "Clip not found.")
    p = db.get_project(c["project_id"])
    a0, a1 = _analyzed(p)
    lo = max(a0, c["t0"] - min(max(before, 0), 180))
    hi = min(a1 or c["t1"], c["t1"] + min(max(after, 0), 180))
    words = [[w["w"], w["s"], w["e"]] for w in _transcript(p["id"]) if w["e"] >= lo and w["s"] <= hi]
    try:
        min_len = pipeline.clip_min_len(p)[0]
    except Exception:
        min_len = 0.0
    w = wideview.info(c)
    return {"start": c["t0"], "end": c["t1"], "window": [lo, hi], "analyzed": [a0, a1], "words": words,
            "duration": p["duration"], "stream": footage.is_stream_first(p), "min_len": min_len,
            "wide": [w["t0"], w["t1"]] if w else None}


@app.get("/api/clips/{cid}/preview")
def clip_preview(cid: int, before: float = 45, after: float = 45, user=Depends(current_user)):
    """Stream-first projects keep no copy of the whole recording. This fetches (once) a small, low-quality piece around the
    clip for the trim editor and says where in the recording that piece starts."""
    c = db.get_clip(cid, user["id"])
    if not c:
        raise HTTPException(404, "Clip not found.")
    p = db.get_project(c["project_id"])
    if p["src_path"]:
        return {"url": f"/media/source/{p['id']}", "offset": 0.0}
    a0, a1 = _analyzed(p)
    lo = max(a0, c["t0"] - min(max(before, 0), 180))
    hi = min(a1 or c["t1"], c["t1"] + min(max(after, 0), 180))
    w = wideview.info(c)
    near = lambda w: w["t0"] <= max(lo, c["t0"] - 20) + 1.0 and w["t1"] >= min(hi, c["t1"] + 20) - 1.0
    if w and near(w) and before <= wideview.PAD + 0.5 and after <= wideview.PAD + 0.5:   # made ahead: plays at once
        return {"url": f"/media/clipwide/{cid}?v={int(w.get('made') or 0)}", "offset": w["t0"], "window": [w["t0"], w["t1"]]}
    if not c.get("decision") and before <= wideview.PAD + 0.5 and after <= wideview.PAD + 0.5:
        try:      # not made yet (or the clip was trimmed past it): make it now and keep it while the clip waits
            w = wideview.build(cid, force=True)
            if w:
                return {"url": f"/media/clipwide/{cid}?v={int(w.get('made') or 0)}", "offset": w["t0"], "window": [w["t0"], w["t1"]]}
        except Exception:
            traceback.print_exc()
    try:
        path, off = footage.ensure(p["id"], lo, hi, "preview" if footage.source_for(p["id"]).fmt("preview") else "final")
    except Exception as e:
        raise HTTPException(502, f"Couldn't fetch a preview: {e}")
    return {"url": "/media/cache/" + str(Path(path).resolve().relative_to((DATA / "cache").resolve())), "offset": off}


@app.get("/media/cache/{rel:path}")
def media_cache(rel: str, user=Depends(current_user)):
    path = (DATA / "cache" / rel).resolve()
    if (DATA / "cache").resolve() not in path.parents or not path.exists() or path.suffix != ".mp4":
        raise HTTPException(404, "File not found.")
    return FileResponse(path, media_type="video/mp4")


# ------------------------------------------------------------ the three-stage pipeline

@app.get("/api/projects/{pid}/pipeline")
def project_pipeline(pid: int, user=Depends(current_user)):
    if not db.get_project(pid, user["id"]):
        raise HTTPException(404, "Project not found.")
    return orchestrator.state(pid)


@app.post("/api/candidates/{cand_id}/produce")
def produce_candidate(cand_id: int, user=Depends(current_user)):
    """Make a clip from a moment that was rejected (below the quality bar). The analysis is not repeated."""
    cid = orchestrator.make_anyway(cand_id, user["id"])
    if not cid:
        raise HTTPException(400, "That moment can't be made into a clip (it already is one, or it isn't yours).")
    return {"clip_id": cid}


@app.post("/api/probe")
async def probe_link(request: Request, user=Depends(current_user)):
    """Really try a link: find the video, listen to 20 seconds from the middle by every method that applies, and report what
    worked, what it cost and what didn't. Nothing is assumed from the web page alone."""
    import source
    body = await request.json()
    url = (body.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "Paste a full link that starts with http:// or https://")
    return await asyncio.to_thread(source.selftest, url, orchestrator.config(db.get_settings(user["id"]))["max_height"])


def _media(rel, ctype, filename=None):
    path = (DATA / rel).resolve()
    if DATA not in path.parents or not path.exists():
        raise HTTPException(404, "File not found.")
    return FileResponse(path, media_type=ctype, filename=filename)


api2.register(app, current_user, _clip_json, _project_json, DATA, _media)
api3.register(app, current_user, _clip_json, _project_json, db.user_for_session, DATA)
api4.register(app, current_user, DATA)
api4.register_live(app, current_user, DATA)


@app.get("/media/clip/{cid}")
def media_clip(cid: int, dl: int = 0, user=Depends(current_user)):
    c = db.get_clip(cid, user["id"])
    if not c or not c["file"]:
        raise HTTPException(404, "Clip not ready.")
    name = re.sub(r"[^A-Za-z0-9 _-]+", "", c["title"] or f"clip-{cid}").strip()[:60] or f"clip-{cid}"
    return _media(c["file"], "video/mp4", f"{name}.mp4" if dl else None)


@app.get("/media/clipwide/{cid}")
def media_clip_wide(cid: int, user=Depends(current_user)):
    """The footage around a clip (its wide preview), for trimming by hand."""
    c = db.get_clip(cid, user["id"])
    w = wideview.info(c) if c else None
    if not w:
        raise HTTPException(404, "No wide preview for this clip.")
    return _media(w["file"], "video/mp4")


@app.get("/media/source/{pid}")
def media_source(pid: int, user=Depends(current_user)):
    p = db.get_project(pid, user["id"])
    if not p or not p["src_path"]:
        raise HTTPException(404, "No source video.")
    return _media(p["src_path"], mimetypes.guess_type(p["src_path"])[0] or "video/mp4")


@app.get("/media/clipthumb/{cid}")
def media_clip_thumb(cid: int, user=Depends(current_user)):
    c = db.get_clip(cid, user["id"])
    if not c or not c["thumb"]:
        raise HTTPException(404, "No thumbnail.")
    return _media(c["thumb"], "image/jpeg")


@app.get("/media/project/{pid}")
def media_project_thumb(pid: int, user=Depends(current_user)):
    p = db.get_project(pid, user["id"])
    if not p or not p["thumb"]:
        raise HTTPException(404, "No thumbnail.")
    return _media(p["thumb"], "image/jpeg")


# ------------------------------------------------------------ connections / OAuth

@app.get("/api/connections")
def connections(user=Depends(current_user)):
    s = db.get_settings(user["id"])
    conns = {c["platform"]: c for c in db.list_connections(user["id"])}
    out = []
    for key, meta in publish.PLATFORMS.items():
        c = conns.get(key)
        out.append({"platform": key, "label": meta["label"], "connected": bool(c),
                    "account": c["account"] if c else None,
                    "via_buffer": key == "tiktok" and bool(bufferpost.connection(user["id"])),
                    "configured": bool(s.get(meta["id_key"]) and s.get(meta["secret_key"]))})
    return out


@app.get("/oauth/{platform}/start")
def oauth_start(platform: str, user=Depends(current_user)):
    if platform not in publish.PLATFORMS:
        raise HTTPException(404, "Unknown platform.")
    s = db.get_settings(user["id"])
    try:
        state = secrets.token_urlsafe(24)
        _oauth_states[state] = (user["id"], platform, time.time())
        url = publish.auth_url(platform, s, publish.redirect_uri(s, platform, PORT), state)
    except publish.PublishError as e:
        return RedirectResponse(f"/#/connections?error={_q(str(e))}")
    return RedirectResponse(url)


def _q(s):
    from urllib.parse import quote
    return quote(s)


@app.get("/oauth/{platform}/callback")
def oauth_callback(platform: str, code: str = "", state: str = "", error: str = ""):
    entry = _oauth_states.pop(state, None)
    if platform not in publish.PLATFORMS or not entry or entry[1] != platform or time.time() - entry[2] > 900:
        return RedirectResponse(f"/#/connections?error={_q('That sign-in link expired. Try connecting again.')}")
    if error or not code:
        return RedirectResponse(f"/#/connections?error={_q('Sign-in was cancelled: ' + (error or 'no code returned'))}")
    s = db.get_settings(entry[0])
    try:
        publish.finish_oauth(platform, entry[0], s, code, publish.redirect_uri(s, platform, PORT))
    except Exception as e:
        return RedirectResponse(f"/#/connections?error={_q(str(e))}")
    if platform == "youtube":
        db.set_setting(entry[0], "posting_stopped", "")      # signed in again: no need to wait out the hour
        db.set_setting(entry[0], "posting_stopped_told", "")
    return RedirectResponse(f"/#/connections?connected={platform}")


@app.delete("/api/connections/{platform}")
def disconnect(platform: str, user=Depends(current_user)):
    db.delete_connection(user["id"], platform)
    return {"ok": True}


# ------------------------------------------------------------ publishing

@app.post("/api/clips/{cid}/manual-publish")
async def manual_publish(cid: int, request: Request, user=Depends(current_user)):
    """Note that you posted this clip yourself (e.g. uploaded it in the TikTok app or website)."""
    c = db.get_clip(cid, user["id"])
    if not c:
        raise HTTPException(404, "Clip not found.")
    body = await request.json()
    plat = body.get("platform")
    if plat not in ("tiktok", "youtube", "instagram"):
        raise HTTPException(400, "Pick TikTok, YouTube or Instagram.")
    url = str(body.get("url") or "").strip()[:500]
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(400, "The post link should start with https://")
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, message, created, mode, updated) VALUES(?,?,?,?,?,?,?,?,?)",
         (cid, user["id"], plat, "done", url or None, "Posted by hand", time.time(), "by_hand", time.time()))
    import campaigns
    campaigns.on_posted(user["id"], cid, plat, url)
    return {"ok": True, "to_submit": campaigns.waiting_for_clip(user["id"], cid)}


@app.post("/api/clips/{cid}/publish")
async def publish_clip(cid: int, request: Request, user=Depends(current_user)):
    c = db.get_clip(cid, user["id"])
    if not c or c["status"] != "ready":
        raise HTTPException(400, "Wait for this clip to finish rendering.")
    body = await request.json()
    st = db.get_settings(user["id"])
    pmode = publishing.mode(st)
    if pmode == "full_manual":
        raise HTTPException(400, "Publishing is set to full manual: ClipForge doesn't upload. Export the clip, post it "
                                 "yourself, then mark it as posted. (Change this in Settings → Publishing.)")
    if "instagram" in (body.get("platforms") or []):
        raise HTTPException(400, publishing.INSTAGRAM_NOTE)
    platforms = [p for p in body.get("platforms", []) if p in publish.PLATFORMS]
    if not platforms:
        raise HTTPException(400, "Pick at least one platform.")
    if c.get("decision") != "approved":
        if pmode == "manual_review" and not body.get("approve"):
            raise HTTPException(400, "Approve this clip first (manual review mode), or tick 'Approve it' when publishing.")
        if body.get("approve"):
            rules.record_feedback(c, user["id"], "approved", "")
    for p in platforms:
        d = publishing.duplicate(cid, p)
        if d and not body.get("repost"):
            raise HTTPException(409, f"This clip {'is already on' if d['status'] == 'done' else 'is already being posted to'} "
                                     f"{publish.PLATFORMS[p]['label']}. Tick 'post it again' to post a second copy.")
    if c.get("qa") == "fail" and not body.get("override"):
        raise HTTPException(400, "This clip doesn't meet its campaign's rules yet. Fix the items marked in red, or publish anyway.")
    proj = db.get_project(c["project_id"])
    for p in platforms:
        ok, why = rules.platform_allowed(proj, p)
        if not ok and not body.get("override"):
            raise HTTPException(400, why)
    for p in platforms:
        if not db.get_connection(user["id"], p):
            raise HTTPException(400, f"{publish.PLATFORMS[p]['label']} isn't connected.")
    ids = []
    for p in platforms:
        try:
            ids.append(publishing.start(user["id"], c, p, body, how="manual"))
        except ValueError as e:
            raise HTTPException(409, str(e))
    return {"ids": ids}


@app.get("/api/clips/{cid}/publishes")
def clip_publishes(cid: int, user=Depends(current_user)):
    if not db.get_clip(cid, user["id"]):
        raise HTTPException(404, "Clip not found.")
    return db.q("SELECT id, platform, status, url, message, created FROM publishes WHERE clip_id=? ORDER BY id DESC",
                (cid,))


# ------------------------------------------------------------ updates

@app.get("/api/update/check")
def update_check(force: int = 0, user=Depends(current_user)):
    st = db.get_settings(user["id"])
    return {**updater.check(st, force=bool(force)), "auto": autoupdate.status(st)}


@app.post("/api/update/apply")
def update_apply(user=Depends(current_user)):
    if autoupdate.posting(time.time()):          # the only thing "Update now" waits for: a cut-off post can't be retried safely
        raise HTTPException(409, "A clip is being posted right now. Try again in a minute.")
    try:
        return updater.apply(db.get_settings(user["id"]), PORT)
    except Exception as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------ Mac launcher (so Terminal is never needed)

APP_ROOT = Path(__file__).resolve().parent
LAUNCHER = Path(os.environ.get("APP_DEST") or (Path.home() / "Applications")) / "ClipForge.app"


def _install_launcher():
    """Make ~/Applications/ClipForge.app, a normal Mac app that starts ClipForge in the background."""
    r = subprocess.run(["bash", str(APP_ROOT / "install_app.sh"), str(APP_ROOT), str(PORT)],
                       capture_output=True, text=True, timeout=120)
    return r.returncode == 0 and LAUNCHER.exists()


def _in_protected_folder():
    """macOS stops background apps (like the ClipForge app) from reading Downloads, Documents and Desktop."""
    try:
        parts = APP_ROOT.relative_to(Path.home()).parts
    except ValueError:
        return False
    return bool(parts) and (parts[0] in ("Downloads", "Documents", "Desktop") or "Mobile Documents" in parts)


@app.post("/api/relocate")
def relocate(request: Request, user=Depends(current_user)):
    """Move the ClipForge folder to ~/ClipForge and restart from there (the fix for the app not opening)."""
    if request.headers.get("x-clipforge") != "1":
        raise HTTPException(403, "Not allowed.")
    dest = Path.home() / "ClipForge"
    if sys.platform != "darwin" or not _in_protected_folder():
        raise HTTPException(400, "ClipForge is already in a good place.")
    if dest.exists():
        raise HTTPException(400, f"{dest} already exists. Rename or remove it first.")
    import tempfile
    script = Path(tempfile.gettempdir()) / "clipforge_move_home.sh"
    shutil.copyfile(APP_ROOT / "move_home.sh", script)
    subprocess.Popen(["bash", str(script), str(APP_ROOT), str(dest), str(PORT)], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    threading.Timer(0.8, _hard_exit).start()
    return {"ok": True, "to": str(dest)}


@app.get("/api/launcher")
def launcher_status(user=Depends(current_user)):
    exe = LAUNCHER / "Contents" / "MacOS" / "ClipForge"

    def tail(p, n=12):
        try:
            return "\n".join(Path(p).read_text(errors="ignore").splitlines()[-n:])
        except Exception:
            return ""
    return {"mac": sys.platform == "darwin", "installed": LAUNCHER.exists(), "path": str(LAUNCHER),
            "folder": str(APP_ROOT), "launcher_ok": exe.exists() and "launcher-v2" in exe.read_text(errors="ignore")
            if exe.exists() else False, "has_launch_sh": (APP_ROOT / "launch.sh").exists(),
            "has_venv": (APP_ROOT / ".venv" / "bin" / "python").exists(), "port": PORT,
            "protected": _in_protected_folder(), "new_home": str(Path.home() / "ClipForge"),
            "launcher_log": tail(Path.home() / "Library" / "Logs" / "ClipForge-launcher.log"),
            "server_log": tail(APP_ROOT / "data" / "server.log")}


@app.post("/api/launcher")
def launcher_install(request: Request, user=Depends(current_user)):
    if request.headers.get("x-clipforge") != "1":
        raise HTTPException(403, "Not allowed.")
    if sys.platform != "darwin":
        raise HTTPException(400, "This is only for Mac.")
    if not (APP_ROOT / ".venv" / "bin" / "python").exists():
        raise HTTPException(400, "ClipForge was not started from its own folder, so the app can't be made automatically.")
    try:
        ok = _install_launcher()
    except Exception as e:
        raise HTTPException(500, f"Could not install the app: {e}")
    if not ok:
        raise HTTPException(500, "Could not install the app.")
    return {"ok": True, "path": str(LAUNCHER)}


# ------------------------------------------------------------ quit

def _hard_exit():
    try:
        import live
        live.stop_all()          # stop any live recorders first (os._exit skips the usual clean-up)
    except Exception:
        pass
    os._exit(0)


@app.post("/api/quit")
def quit_app(request: Request):
    if request.headers.get("x-clipforge") != "1":
        raise HTTPException(403, "Not allowed.")
    threading.Timer(0.6, _hard_exit).start()
    return {"ok": True}


# ------------------------------------------------------------ static

# The old vanilla-JS dashboard. Updates copy new files over the folder and never delete, so these would otherwise
# stay on installed copies. Exactly these four files are removed, and nothing else in static/ is touched.
OLD_DASHBOARD_FILES = ("index.html", "app.js", "app2.js", "style.css")


def remove_old_dashboard(folder=None):
    folder = Path(folder or HERE / "static")
    removed = []
    for name in OLD_DASHBOARD_FILES:
        f = folder / name
        try:
            if f.is_file() and not f.is_symlink():
                f.unlink()
                removed.append(name)
        except OSError:
            pass
    return removed


remove_old_dashboard()


@app.get("/")
def index():
    """The React dashboard (built into static/dist). Vite gives its files content-hashed names, so every update is
    fetched fresh."""
    dist = HERE / "static" / "dist" / "index.html"
    if dist.exists():
        return HTMLResponse(dist.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})
    return HTMLResponse("<p>ClipForge's dashboard files are missing. Press Update in the ClipForge app, or reinstall it.</p>",
                        status_code=500)


@app.get("/classic")
def classic():
    """The old dashboard was removed; old bookmarks land on the current one."""
    return RedirectResponse("/", status_code=307)


class FreshStatic(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", FreshStatic(directory=HERE / "static"), name="static")


def main():
    url = f"http://localhost:{PORT}"
    print(f"\n  ClipForge is running at {url}\n  Close this window to stop it.\n")
    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


def _auto_install_launcher():
    try:
        if sys.platform != "darwin" or not (APP_ROOT / ".venv" / "bin" / "python").exists():
            return
        exe = LAUNCHER / "Contents" / "MacOS" / "ClipForge"
        # install it if missing, and replace an older launcher with the current one
        if not exe.exists() or "launcher-v2" not in exe.read_text(errors="ignore"):
            _install_launcher()
    except Exception:
        pass


if __name__ == "__main__":
    threading.Thread(target=_auto_install_launcher, daemon=True).start()
    main()
