"""Claude sets up campaigns here, without opening ClipForge in a browser.

Claude looks for campaigns on contentrewards.com and joins the good ones, but it may not open ClipForge in Chrome. So it
leaves notes (one JSON file each) in data/campaign_inbox on the Mac, and ClipForge reads them every minute:

  {"action": "set", "url": "https://contentrewards.com/c/campaigns/...", "name": "...", "brief": "...", "cpm": 1.5, ...,
   "creators": ["https://kick.com/name"], "videos": ["https://youtu.be/...", {"url": "...", "from": "1:00", "to": "9:30"}],
   "alert": "Joined and set up"}
      adds the campaign, or changes the one with that link (or "id"). Only the fields in the note are changed. Creators
      are added if they're new and linked to the campaign; each video is clipped once. When only some of a creator's
      videos count, "only_titles": "GTA 6, GTA VI" clips just those with one of these in the title.
  {"action": "remove", "id": 7, "pause_creators": true}
      deletes a campaign you're no longer in. Its details and submissions are kept in the "removed" folder first.

What happened is written to done/<note name>.json, and state.json always lists the campaigns as ClipForge has them.
A note can't post anything, change any setting or touch another campaign's creators.
"""
import json
import os
import re
import threading
import time
import traceback
from pathlib import Path

from fastapi import HTTPException

import db

_busy = threading.Lock()
WAITING = 30 * 60          # a clip posted this recently may still have to be submitted


class Problem(Exception):
    pass


def folder():
    data = Path(os.environ.get("CLIPFORGE_DATA") or Path(__file__).parent / "data")
    return Path(os.environ.get("CLIPFORGE_CAMPAIGN_INBOX") or data / "campaign_inbox")


def owner():
    """ClipForge on a Mac has one person: whoever signed up first."""
    return db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)


def _key(url):
    return re.sub(r"^https?://(www\.)?|[?#].*$|/+$", "", (url or "").strip().lower())


def _find(user, note):
    """The campaign a note is about, or None when there is none yet."""
    if note.get("id"):
        c = db.q("SELECT * FROM campaigns WHERE id=? AND user_id=?", (note["id"], user["id"]), one=True)
        if not c:
            raise Problem(f"There is no campaign number {note['id']}.")
        return c
    if not _key(note.get("url")):
        raise Problem("The note needs the campaign's link or number.")
    same = [c for c in db.q("SELECT * FROM campaigns WHERE user_id=? ORDER BY id", (user["id"],))
            if _key(c["url"]) == _key(note["url"])]
    if len(same) > 1:
        raise Problem("Several campaigns have that link (numbers " + ", ".join(str(c["id"]) for c in same) + "). Use the number.")
    return same[0] if same else None


def _creator(user, camp, text):
    """Link one channel to the campaign, adding it first if it's new. -> {"id", "name", "new"}"""
    import api2
    import monitor
    try:
        plat, handle, url = monitor.parse_creator(text)
    except ValueError as e:
        raise Problem(str(e))
    have = db.q("SELECT * FROM creators WHERE user_id=? AND platform=? AND LOWER(handle)=?",
                (user["id"], plat, handle.lower()), one=True)
    if have:
        other = have["campaign_id"] not in (None, camp["id"]) and db.q(
            "SELECT name FROM campaigns WHERE id=? AND active=1", (have["campaign_id"],), one=True)
        if other:
            raise Problem(f"{have['name']} already belongs to the campaign {other['name']}.")
        db.update("creators", have["id"], campaign_id=camp["id"], status="active")
        return {"id": have["id"], "name": have["name"], "new": False}
    info, problem = monitor.identify(plat, handle, url, db.get_settings(user["id"]))
    if not info and problem and problem[0] == "notfound":
        raise Problem(problem[1])
    cid = api2.insert_creator(user, plat, handle, url, info or {}, {"campaign_id": camp["id"]})
    threading.Thread(target=monitor.scan_creator, args=(cid, True), daemon=True).start()
    return {"id": cid, "name": (info or {}).get("name") or handle, "new": True}


def _video(user, camp, v):
    """Clip one video for the campaign, once. -> {"url", "project_id", "started"}"""
    import campaigns
    import monitor
    import pipeline
    import rules
    v = v if isinstance(v, dict) else {"url": v}
    url = str(v.get("url") or "").strip()[:400]
    if not re.match(r"https?://", url):
        raise Problem("A video link should start with https://")
    try:
        t0, t1 = campaigns.parse_clock(v.get("from")) or 0, campaigns.parse_clock(v.get("to")) or 0
    except ValueError:
        raise Problem("Write video times like 1:02:30.")
    if t1 and t1 - t0 < campaigns.MIN_WINDOW:
        raise Problem("The part of the video to clip is too short.")
    prof = db.q("SELECT * FROM profiles WHERE id=? AND user_id=?", (camp.get("profile_id"), user["id"]), one=True) \
        if camp.get("profile_id") else None
    opts = rules.project_options(user["id"], {"user_id": user["id"], "creator": None, "campaign": camp, "profile": prof,
                                              "extra": ""},
                                 base={"range_start": t0, "range_end": t1, "campaign_video": True})
    key = monitor.video_key(url)
    with monitor.queue_lock:
        for p in db.q("SELECT id, source, campaign_id FROM projects WHERE user_id=? AND kind='url'", (user["id"],)):
            if (monitor.video_key(p["source"]) == key) if key else p["source"] == url:
                return {"url": url, "project_id": p["id"], "started": False,
                        "other_campaign": p["campaign_id"] != camp["id"]}
        pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created, "
                   "campaign_id, profile_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (user["id"], str(v.get("title") or (camp["name"] + " video"))[:200], url, "url", "queued", 0,
                    "Waiting to start…", json.dumps(opts), time.time(), camp["id"], (prof or {}).get("id")))
    pipeline.submit(pipeline.run_project, pid, prio=1)
    return {"url": url, "project_id": pid, "started": True}


FIELDS = ("name", "url", "submit_url", "start_date", "end_date", "platforms", "min_len", "max_len", "attribution",
          "hashtags", "editing", "restrictions", "instructions", "payout_type", "cpm", "flat_fee", "budget", "currency",
          "brief", "submit_minutes", "joined", "active", "clip_profile", "video_url", "video_from", "video_to",
          "tag_youtube", "tag_tiktok", "only_titles")


def _set(user, note):
    import alerts
    import api2
    cur = _find(user, note)
    body = {k: note[k] for k in FIELDS if k in note}
    if cur and "joined" in body and bool(body["joined"]) == bool(cur["joined"]):
        del body["joined"]                              # keep the date it was joined
    if not cur:
        body.setdefault("submit_url", body.get("url"))
    camp = api2.save_campaign(user, body, cur["id"] if cur else None)
    out = {"ok": True, "id": camp["id"], "name": camp["name"], "new": not cur, "creators": [], "videos": [], "problems": []}
    for key, fn in (("creators", _creator), ("videos", _video)):
        for item in note.get(key) or []:                # one bad link doesn't stop the others
            try:
                out[key].append(fn(user, camp, item))
            except (Problem, HTTPException) as e:
                out["problems"].append({"item": item, "problem": getattr(e, "detail", None) or str(e)})
    if note.get("alert"):
        out["alert"] = alerts.push(user["id"], str(note.get("alert_title") or camp["name"])[:120], str(note["alert"])[:600],
                                   click=camp["url"] or "", tags=["clipboard"], force=True, wait=True)[0]
    return out


def _remove(user, note):
    import api2
    camp = _find(user, note)
    if not camp:
        return {"ok": True, "gone": True}
    subs = db.q("SELECT * FROM submissions WHERE campaign_id=? AND user_id=?", (camp["id"], user["id"]))
    if any(s["status"] == "posted" and (s["posted_at"] or 0) > time.time() - WAITING for s in subs):
        raise Problem("A clip for this campaign was posted in the last 30 minutes and may still have to be submitted.")
    crs = db.q("SELECT id, name FROM creators WHERE campaign_id=? AND user_id=?", (camp["id"], user["id"]))
    keep = folder() / "removed"
    keep.mkdir(parents=True, exist_ok=True)
    _write(keep / f"campaign-{camp['id']}.json", {"campaign": camp, "submissions": subs, "creators": crs, "removed": time.time()})
    api2.remove_campaign(user, camp["id"])
    if note.get("pause_creators"):
        for c in crs:
            db.update("creators", c["id"], status="paused")
    return {"ok": True, "id": camp["id"], "name": camp["name"], "submissions_kept": len(subs)}


def _write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_notes():
    """Carry out every waiting note, oldest first. Returns how many worked."""
    box = folder()
    user = owner()
    if not user or not box.is_dir():
        return 0
    done, n = box / "done", 0
    for f in sorted(box.glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name)):
        if f.name == "state.json":
            continue
        try:
            note = json.loads(f.read_text(encoding="utf-8"))
            do = {"set": _set, "remove": _remove}.get(note.get("action")) if isinstance(note, dict) else None
            if not do:
                raise Problem("The note's action should be set or remove.")
            res = do(user, note)
            n += 1
        except (Problem, HTTPException, ValueError) as e:
            res = {"ok": False, "problem": getattr(e, "detail", None) or str(e)}
        except Exception as e:
            traceback.print_exc()
            res = {"ok": False, "problem": f"{type(e).__name__}: {e}"}
        done.mkdir(exist_ok=True)
        _write(done / f.name, {**res, "at": time.time()})
        f.unlink(missing_ok=True)
    return n


def write_state():
    """The campaigns, their creators, videos and submissions, for Claude to read. No settings, keys or links to files."""
    box = folder()
    user = owner()
    if not user:
        return
    camps = []
    for c in db.q("SELECT * FROM campaigns WHERE user_id=? ORDER BY id", (user["id"],)):
        camps.append({**{k: c[k] for k in ("id", *FIELDS)},
                      "creators": db.q("SELECT id, name, platform, handle, status FROM creators WHERE campaign_id=?", (c["id"],)),
                      "videos": db.q("SELECT p.id, p.source, p.status, p.message, (SELECT COUNT(*) FROM clips k WHERE "
                                     "k.project_id=p.id) AS clips FROM projects p WHERE p.campaign_id=? ORDER BY p.id DESC "
                                     "LIMIT 20", (c["id"],)),
                      "submissions": {r["status"]: r["n"] for r in db.q(
                          "SELECT status, COUNT(*) AS n FROM submissions WHERE campaign_id=? GROUP BY status", (c["id"],))}})
    box.mkdir(parents=True, exist_ok=True)
    try:
        old = json.loads((box / "state.json").read_text(encoding="utf-8")).get("campaigns")
    except Exception:
        old = None
    if old != camps:
        _write(box / "state.json", {"campaigns": camps, "written": time.time()})


def sweep(wait=False):
    """Called every minute by the monitor. Looking up a new channel can take a while, so notes are read on the side."""
    if not _busy.acquire(blocking=False):
        return

    def go():
        try:
            read_notes()
            write_state()
        except Exception:
            traceback.print_exc()
        finally:
            _busy.release()
    if wait:
        go()
    else:
        threading.Thread(target=go, daemon=True).start()
