"""Endpoints for the React dashboard: overview numbers, detected videos, single-clip view, analytics, publishing
history, local AI status, and a WebSocket that tells open dashboards when something changed."""
import asyncio
import json
import os
import platform
import shutil
import time
import urllib.request

from fastapi import Depends, HTTPException, WebSocket, WebSocketDisconnect

import db
import engine
import localai
import queuerules
import handpost
import permissions

OLLAMA = "http://localhost:11434"
DATA = None

# Small models that run on an 8 GB Apple Silicon Mac. Sizes are the download size; memory use while running is a bit
# more. Shown as suggestions only: ClipForge never assumes one is installed.
RECOMMENDED = [
    {"name": "llama3.2:3b", "kind": "text", "size_gb": 2.0, "ram_gb": 4, "note": "Fast, good for titles, captions and second opinions on 8 GB Macs."},
    {"name": "qwen2.5:7b", "kind": "text", "size_gb": 4.7, "ram_gb": 8, "note": "Better judgement on humour and context. Needs 16 GB to run comfortably next to transcription."},
    {"name": "llama3.1:8b", "kind": "text", "size_gb": 4.9, "ram_gb": 8, "note": "Solid all-rounder; the model ClipForge's earlier versions suggested."},
    {"name": "moondream", "kind": "vision", "size_gb": 1.7, "ram_gb": 3, "note": "Tiny vision model for describing what is on screen."},
    {"name": "llava:7b", "kind": "vision", "size_gb": 4.7, "ram_gb": 8, "note": "Stronger vision model; 16 GB recommended."},
]
WHISPER_MODELS = [("", "Automatic"), ("tiny", "tiny (75 MB, fastest)"), ("base", "base (145 MB)"), ("small", "small (480 MB)"),
                  ("medium", "medium (1.5 GB)"),
                  ("large-v3-turbo", "large-v3-turbo (1.6 GB, nearly as accurate, much faster)"),
                  ("large-v3", "large-v3 (3 GB, most accurate; runs as turbo on Macs under 16 GB)")]


def _recorded(uid):
    import intel
    perf = intel.latest_performance(uid)
    subs = db.q("SELECT earnings, views FROM submissions WHERE user_id=?", (uid,))
    views = [r["views"] for r in perf if r["views"] is not None]
    earn = [r["earnings"] for r in perf if r["earnings"] is not None] + [r["earnings"] for r in subs if r["earnings"] is not None]
    return {"views": sum(views) if views else None, "earnings": round(sum(earn), 2) if earn else None}


_mlx_job = {"state": None, "message": ""}


def engine_apple():
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def _since(days):
    return time.time() - days * 86400


def _ollama_get(path, timeout=2.5):
    with urllib.request.urlopen(OLLAMA + path, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def ollama_status():
    out = {"installed": bool(shutil.which("ollama")) or os.path.exists("/Applications/Ollama.app"), "running": False,
           "models": [], "error": None, "version": None}
    try:
        out["version"] = _ollama_get("/api/version").get("version")
        out["models"] = [{"name": m.get("name"), "size_gb": round((m.get("size") or 0) / 1e9, 1),
                          "family": (m.get("details") or {}).get("family"),
                          "params": (m.get("details") or {}).get("parameter_size")}
                         for m in _ollama_get("/api/tags").get("models", [])]
        out["running"] = True
    except Exception as e:  # not running or not installed: say so, never crash
        out["error"] = "Ollama isn't running on this Mac." if out["installed"] else "Ollama isn't installed."
        out["detail"] = type(e).__name__
    return out


def system_info():
    total = None
    try:
        if hasattr(os, "sysconf"):
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        total = None
    if not total and platform.system() == "Darwin":      # macOS doesn't always offer SC_PHYS_PAGES
        try:
            import subprocess
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=3).stdout.strip())
        except Exception:
            total = None
    du = shutil.disk_usage(str(DATA or "."))
    return {"machine": platform.machine(), "system": platform.system(), "release": platform.release(),
            "apple_silicon": platform.system() == "Darwin" and platform.machine() == "arm64",
            "cpus": os.cpu_count(), "ram_gb": round(total / 1e9, 1) if total else None,
            "disk_free_gb": round(du.free / 1e9, 1), "disk_total_gb": round(du.total / 1e9, 1),
            "load": [round(x, 2) for x in os.getloadavg()] if hasattr(os, "getloadavg") else None}


def change_stamp(user_id):
    """A cheap fingerprint of everything the dashboard shows. When it changes, open pages refetch."""
    r = db.q("""SELECT
        (SELECT COALESCE(MAX(id),0)||':'||COUNT(*)||':'||COALESCE(SUM(progress),0)||':'||GROUP_CONCAT(status) FROM projects WHERE user_id=?) AS p,
        (SELECT COALESCE(MAX(c.id),0)||':'||COUNT(*)||':'||COALESCE(SUM(c.version),0)||':'||COALESCE(GROUP_CONCAT(c.status||COALESCE(c.decision,'')),'')
           FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=?) AS c,
        (SELECT COALESCE(MAX(id),0)||':'||COALESCE(GROUP_CONCAT(status),'') FROM streams WHERE user_id=?) AS s,
        (SELECT COALESCE(MAX(id),0)||':'||COALESCE(SUM(seen),0) FROM notifications WHERE user_id=?) AS n,
        (SELECT COALESCE(GROUP_CONCAT(COALESCE(last_status,'')||COALESCE(last_check,0)),'') FROM creators WHERE user_id=?) AS cr,
        (SELECT COALESCE(MAX(id),0)||':'||COALESCE(GROUP_CONCAT(status),'') FROM publishes WHERE user_id=?) AS pub""",
             (user_id,) * 6, one=True)
    return "|".join(str(v) for v in r.values())


def register(app, current_user, clip_json, project_json, user_for_token, data_dir=None):
    global DATA
    DATA = data_dir
    localai.configure(data_dir)
    @app.get("/api/features")
    def features(user=Depends(current_user)):
        return {"dead_air": hasattr(engine, "dead_air_plan"), "permissions": True, "websocket": True}

    @app.get("/api/overview")
    def overview(user=Depends(current_user)):
        uid = user["id"]
        one = lambda sql, *a: (db.q(sql, a, one=True) or {}).get("n") or 0
        day = _since(1)
        return {
            "creators": one("SELECT COUNT(*) AS n FROM creators WHERE user_id=?", uid),
            "monitored": one("SELECT COUNT(*) AS n FROM creators WHERE user_id=? AND status='active'", uid),
            "live": one("SELECT COUNT(*) AS n FROM creators WHERE user_id=? AND last_status='live'", uid),
            "new_videos": one("SELECT COUNT(*) AS n FROM streams WHERE user_id=? AND found>=?", uid, day),
            "processing_projects": one("SELECT COUNT(*) AS n FROM projects WHERE user_id=? AND status NOT IN ('done','error')", uid),
            "processing_clips": one("SELECT COUNT(*) AS n FROM clips c JOIN projects p ON p.id=c.project_id "
                                    "WHERE p.user_id=? AND c.status IN ('queued','rendering')", uid),
            "awaiting_review": queuerules.awaiting_count(uid),
            "failed_qc": one("SELECT COUNT(*) AS n FROM clips c JOIN projects p ON p.id=c.project_id "
                             "WHERE p.user_id=? AND c.decision IS NULL AND json_extract(c.qc,'$.ok') IS 0", uid),
            "finished": one("SELECT COUNT(*) AS n FROM clips c JOIN projects p ON p.id=c.project_id "
                            "WHERE p.user_id=? AND c.status='ready'", uid),
            "top_score_today": (db.q("SELECT MAX(c.score) AS n FROM clips c JOIN projects p ON p.id=c.project_id "
                                     "WHERE p.user_id=? AND c.created>=?", (uid, day), one=True) or {}).get("n"),
            "active_campaigns": one("SELECT COUNT(*) AS n FROM campaigns WHERE user_id=? AND active=1", uid),
            "published": one("SELECT COUNT(DISTINCT clip_id) AS n FROM publishes WHERE user_id=? AND status='done'", uid),
            # views and earnings are only shown once they are really recorded (never estimated here)
            **_recorded(uid),
            "expiring_permissions": sum(1 for r in db.q("SELECT * FROM permissions WHERE user_id=?", (uid,))
                                        if permissions.to_json(r)["state"] == "expiring"),
            "unread": one("SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND seen=0", uid),
            "post_by_hand": handpost.waiting_count(uid),
        }

    @app.get("/api/streams")
    def all_streams(limit: int = 100, user=Depends(current_user)):
        rows = db.q("SELECT s.*, c.name AS cname, c.handle AS chandle FROM streams s JOIN creators c ON c.id=s.creator_id "
                    "WHERE s.user_id=? ORDER BY COALESCE(s.started, s.found) DESC LIMIT ?",
                    (user["id"], max(1, min(limit, 500))))
        return [{**{k: s[k] for k in ("id", "creator_id", "title", "url", "started", "duration", "state", "status",
                                      "project_id", "error", "attempts", "next_try", "platform", "found")},
                 "creator": s["cname"] or s["chandle"]} for s in rows]

    @app.get("/api/clips/{cid}")
    def get_clip(cid: int, user=Depends(current_user)):
        c = db.get_clip(cid, user["id"])
        if not c:
            raise HTTPException(404, "Clip not found.")
        p = db.get_project(c["project_id"])
        out = clip_json(c)
        out["project"] = project_json(p)
        return out

    @app.get("/api/analytics")
    def analytics(days: int = 8, user=Depends(current_user)):
        uid, since = user["id"], _since(max(1, min(days, 365)))
        clips = db.q("SELECT c.score, c.decision, c.status, c.created, p.creator_name, cr.name AS cname FROM clips c "
                     "JOIN projects p ON p.id=c.project_id LEFT JOIN creators cr ON cr.id=p.creator_id "
                     "WHERE p.user_id=? AND c.created>=?", (uid, since))
        pubs = db.q("SELECT platform, status, message, created FROM publishes WHERE user_id=? AND created>=?", (uid, since))
        by_day = {}
        for c in clips:
            d = time.strftime("%Y-%m-%d", time.localtime(c["created"] or 0))
            row = by_day.setdefault(d, {"day": d, "clips": 0, "approved": 0, "rejected": 0})
            row["clips"] += 1
            if c["decision"] in ("approved", "rejected"):
                row[c["decision"]] += 1
        by_creator = {}
        for c in clips:
            k = c["cname"] or c["creator_name"] or "Uploaded videos"
            r = by_creator.setdefault(k, {"creator": k, "clips": 0, "approved": 0, "rejected": 0, "score_sum": 0})
            r["clips"] += 1
            r["score_sum"] += c["score"] or 0
            if c["decision"] in ("approved", "rejected"):
                r[c["decision"]] += 1
        for r in by_creator.values():
            r["avg_score"] = round(r.pop("score_sum") / r["clips"]) if r["clips"] else None
        scored = [c["score"] for c in clips if c["score"] is not None]
        ap = [c["score"] for c in clips if c["decision"] == "approved" and c["score"] is not None]
        rj = [c["score"] for c in clips if c["decision"] == "rejected" and c["score"] is not None]
        avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
        plat = {}
        for p in pubs:
            r = plat.setdefault(p["platform"], {"platform": p["platform"], "done": 0, "error": 0, "other": 0, "by_hand": 0})
            if p["status"] == "done":
                r["done"] += 1
                if (p["message"] or "").lower().startswith("posted by hand"):
                    r["by_hand"] += 1
            elif p["status"] == "error":
                r["error"] += 1
            else:
                r["other"] += 1
        return {"days": days, "clips": len(clips), "approved": len(ap), "rejected": len(rj),
                "avg_score": avg(scored), "avg_score_approved": avg(ap), "avg_score_rejected": avg(rj),
                "by_day": sorted(by_day.values(), key=lambda r: r["day"]),
                "by_creator": sorted(by_creator.values(), key=lambda r: -r["clips"]),
                "publishing": list(plat.values()),
                "views_tracked": _recorded(uid)["views"] is not None, **{"recorded": _recorded(uid)}}

    @app.get("/api/publishes")
    def publishes(limit: int = 100, user=Depends(current_user)):
        return db.q("SELECT pb.id, pb.clip_id, pb.platform, pb.status, pb.url, pb.message, pb.created, c.title, c.score "
                    "FROM publishes pb LEFT JOIN clips c ON c.id=pb.clip_id WHERE pb.user_id=? ORDER BY pb.id DESC LIMIT ?",
                    (user["id"], max(1, min(limit, 500))))

    @app.get("/api/ai/status")
    def ai_status(user=Depends(current_user)):
        st = db.get_settings(user["id"])
        dm, dev = engine.default_model()
        jobs = db.q("SELECT j.kind, j.status, COUNT(*) AS n FROM jobs j JOIN projects p ON p.id=j.project_id "
                    "WHERE p.user_id=? GROUP BY j.kind, j.status", (user["id"],))
        import claudeplan
        import claudewriter
        claude = {**claudewriter.status(), "key_set": bool(st.get("anthropic_api_key")),
                  "enabled": st.get("claude_writer") != "off",
                  "plan": {**claudeplan.status(), "on": st.get("claude_plan") == "on"}}
        return {"builtin": {**localai.status(), "enabled": st.get("builtin_ai") != "off"}, "claude": claude,
                "ollama": ollama_status(), "recommended": RECOMMENDED, "system": system_info(),
                "selected": {"text": st.get("ollama_model") or "", "vision": st.get("vision_model") or "",
                             "whisper": st.get("whisper_model") or ""},
                "whisper": {"models": WHISPER_MODELS, "default": dm, "device": dev,
                            "mlx_available": _has_module("mlx_whisper"), "mlx_possible": engine_apple(),
                            "mlx_install": dict(_mlx_job)},
                "jobs": jobs}

    @app.post("/api/ai/install-mlx")
    def install_mlx(user=Depends(current_user)):
        """Install MLX Whisper in the background (about 1 GB: it brings PyTorch). Apple Silicon Macs only."""
        if not engine_apple():
            raise HTTPException(400, "MLX Whisper only runs on Apple Silicon Macs (M1 or newer).")
        if _mlx_job.get("state") == "running":
            return dict(_mlx_job)
        import subprocess
        import sys
        import threading

        def run():
            _mlx_job.update(state="running", message="Installing MLX Whisper (about 1 GB)… you can keep working.")
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "mlx-whisper"],
                               capture_output=True, text=True)
            if r.returncode == 0:
                _mlx_job.update(state="done", message="Installed. Restart ClipForge (Settings → Quit, then open it) to use it.")
            else:
                _mlx_job.update(state="error", message="Install failed: " + (r.stderr or r.stdout)[-300:])
        threading.Thread(target=run, daemon=True).start()
        return {"state": "running"}

    @app.post("/api/ai/claude-plan/setup")
    def claude_plan_setup(user=Depends(current_user)):
        """Install Claude Code if it's missing, then open Anthropic's sign-in page. Runs in the background."""
        import claudeplan
        db.set_setting(user["id"], "claude_plan", "on")
        db.set_setting(user["id"], "claude_writer", "")
        return claudeplan.start_setup()

    @app.post("/api/ai/builtin/install")
    def builtin_install(user=Depends(current_user)):
        """Set up the built-in AI and download its two small models in the background (about 3.8 GB)."""
        try:
            return localai.start_install()
        except RuntimeError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/ai/builtin/remove")
    def builtin_remove(user=Depends(current_user)):
        try:
            localai.remove()
        except RuntimeError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/ai/test")
    async def ai_test(request_body: dict, user=Depends(current_user)):
        model = str(request_body.get("model") or "").strip()
        if not model:
            raise HTTPException(400, "Pick a model to test.")
        t0 = time.time()
        if model == "claude-plan":
            import claudeplan
            ok, msg, secs = await asyncio.to_thread(claudeplan.test)
            return {"ok": True, "reply": msg, "seconds": secs} if ok else {"ok": False, "error": msg}
        if model == "claude":
            import claudewriter
            key = (str(request_body.get("key") or "").strip() or db.get_settings(user["id"]).get("anthropic_api_key") or "")
            if not key:
                return {"ok": False, "error": "Paste your Anthropic API key first."}
            ok, msg, secs = await asyncio.to_thread(claudewriter.test, key)
            return {"ok": True, "reply": msg, "seconds": secs} if ok else {"ok": False, "error": msg}
        if model in ("builtin:text", "builtin:vision"):
            kind = model.split(":")[1]
            if not localai.model_ready(kind):
                return {"ok": False, "error": "Download the AI model first."}
            try:
                if kind == "text":
                    reply = await asyncio.to_thread(localai.ask, localai.BUILTIN, "text",
                                                    "Reply with the single word: ready", json_reply=False, max_tokens=8, timeout=240)
                else:
                    reply = await asyncio.to_thread(localai.ask, localai.BUILTIN, "vision",
                                                    "What colour fills this picture? Answer in one word.",
                                                    images=[_test_picture()], json_reply=False, max_tokens=8, timeout=240)
            except Exception as e:
                return {"ok": False, "error": f"It didn't answer ({e}). If this keeps happening, Ollama is a dependable alternative."}
            return {"ok": True, "reply": reply.strip()[:200], "seconds": round(time.time() - t0, 1)}
        try:
            req = urllib.request.Request(OLLAMA + "/api/generate", method="POST", headers={"Content-Type": "application/json"},
                                         data=json.dumps({"model": model, "prompt": "Reply with the single word: ready",
                                                          "stream": False, "options": {"num_predict": 8}}).encode())
            with urllib.request.urlopen(req, timeout=90) as r:
                j = json.loads(r.read().decode() or "{}")
        except Exception as e:
            msg = str(e)
            if "404" in msg:
                msg = f"{model} isn't downloaded. In the Ollama app, pull it first."
            elif "refused" in msg.lower() or "urlopen" in msg.lower():
                msg = "Ollama isn't running."
            return {"ok": False, "error": msg}
        return {"ok": True, "reply": (j.get("response") or "").strip()[:200], "seconds": round(time.time() - t0, 1)}

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        u = user_for_token(sock.cookies.get("cf_session"))
        await sock.accept()
        if not u:
            await sock.send_json({"type": "auth", "ok": False})
            await sock.close()
            return
        last = None
        try:
            while True:
                stamp = await asyncio.to_thread(change_stamp, u["id"])
                if stamp != last:
                    if last is not None:
                        await sock.send_json({"type": "changed", "at": time.time()})
                    last = stamp
                try:
                    await asyncio.wait_for(sock.receive_text(), timeout=2.0)   # keeps the socket alive; pings ignored
                except asyncio.TimeoutError:
                    pass
        except (WebSocketDisconnect, RuntimeError):
            return


def _test_picture():
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (224, 224), (220, 30, 30)).save(b, "JPEG")
    return b.getvalue()


def _has_module(name):
    import importlib.util
    return importlib.util.find_spec(name) is not None
