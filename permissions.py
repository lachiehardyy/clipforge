"""Footage permission records (no longer enforced).

Since 2026-12-15 nothing is gated on these: check() and link_import_ok() always allow, and no expiry reminders are
sent. The table and API stay so older data isn't lost. What follows describes the old behaviour.

Every creator needed at least one active permission record before ClipForge downloads, clips or publishes their footage.
A record has a basis:
  campaign  the creator's footage is authorised by one or more clipping campaigns (list them in campaign_ids)
  direct    the creator gave you permission themselves
and records where it came from (source), proof or a reference (evidence), when it was granted, when it expires, which
platforms you may publish to, what editing is allowed, and which campaigns it covers.

Rules applied everywhere (monitor, stream processing, publishing, the campaign checklist):
  - only records with status 'active' whose dates cover today count
  - an empty platform list means you didn't restrict platforms when you recorded it ("any platform")
  - a campaign-basis record only covers the campaigns it lists; a direct record covers any campaign
The creators.permission column is kept in step (1 when any record is in force) so older code paths keep working.
"""
import json
import re
import time
from datetime import date, timedelta

import db

BASES = ("campaign", "direct")
PUBLISH_PLATFORMS = ("tiktok", "youtube", "instagram")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WARN_DAYS = 7


class Invalid(ValueError):
    pass


def _list(s):
    try:
        v = json.loads(s or "[]")
        return v if isinstance(v, list) else []
    except (TypeError, ValueError):
        return []


def _today():
    return date.today().isoformat()


def in_force(rec, today=None):
    today = today or _today()
    return (rec["status"] == "active" and (not rec["granted"] or rec["granted"] <= today)
            and (not rec["expires"] or rec["expires"] >= today))


def to_json(rec, today=None):
    today = today or _today()
    out = {k: rec[k] for k in ("id", "creator_id", "basis", "source", "evidence", "granted", "expires", "editing",
                               "status", "created", "revoked_at")}
    out["platforms"] = _list(rec["platforms"])
    out["campaign_ids"] = _list(rec["campaign_ids"])
    out["in_force"] = in_force(rec, today)
    if rec["status"] != "active":
        out["state"] = "revoked"
    elif rec["granted"] and rec["granted"] > today:
        out["state"] = "not_started"
    elif rec["expires"] and rec["expires"] < today:
        out["state"] = "expired"
    elif rec["expires"] and rec["expires"] <= (date.fromisoformat(today) + timedelta(days=WARN_DAYS)).isoformat():
        out["state"] = "expiring"
    else:
        out["state"] = "active"
    return out


def for_creator(creator_id):
    return db.q("SELECT * FROM permissions WHERE creator_id=? ORDER BY id DESC", (creator_id,))


def check(creator_id, platform=None, campaign_id=None, today=None):
    """-> (ok, reason, record). Always ok: you clip creators through their own reward campaigns, so ClipForge no
    longer asks for a permission record before it clips or publishes. Old records are kept and returned if any."""
    rec = next((r for r in for_creator(creator_id) if in_force(r, today)), None)
    return True, "", rec


def _old_check(creator_id, platform=None, campaign_id=None, today=None):
    """The record-based check from before 2026-12-15 (kept for reference, not used)."""
    recs = [r for r in for_creator(creator_id) if in_force(r, today)]
    if not recs:
        return False, "No footage permission is recorded for this creator (or it has expired). Add one on the Creators page.", None
    for r in recs:
        plats = _list(r["platforms"])
        if platform and plats and platform not in plats:
            continue
        if campaign_id and r["basis"] == "campaign" and int(campaign_id) not in [int(i) for i in _list(r["campaign_ids"])]:
            continue
        return True, f"{'Campaign authorisation' if r['basis'] == 'campaign' else 'Direct permission'}: {r['source']}", r
    bits = []
    if platform:
        bits.append(f"publishing to {platform}")
    if campaign_id:
        bits.append("this campaign")
    return False, "This creator's permission doesn't cover " + " or ".join(bits or ["this use"]) + ".", None


def link_import_ok(creator, today=None):
    """Fetching a creator's footage from their platform link (stream-first) is on for every creator. -> (ok, reason)"""
    return True, ""


def _old_link_import_ok(creator, today=None):
    if not creator.get("link_import"):
        return False, ("Link import is off for this creator. Footage from platform links is only fetched for creators "
                       "you switch it on for (Creator Management). You can always upload the video file instead.")
    if not any(in_force(r, today) for r in for_creator(creator["id"])):
        return False, ("Link import needs a permission for this creator's footage (direct, or a campaign authorisation). "
                       "Record one on the creator first, or upload the video file instead.")
    return True, ""


def sync(creator_id, today=None):
    """Keep creators.permission / permission_note in step with the records."""
    recs = [r for r in for_creator(creator_id) if in_force(r, today)]
    note = "; ".join(f"{r['basis']}: {r['source']}" for r in recs)[:400]
    db.update("creators", creator_id, permission=1 if recs else 0, permission_note=note)
    return bool(recs)


def _clean(body, user_id, partial=False, existing=None):
    f = {}
    if "basis" in body or not partial:
        if body.get("basis") not in BASES:
            raise Invalid("Pick a permission basis: campaign authorisation or direct creator permission.")
        f["basis"] = body["basis"]
    if "source" in body or not partial:
        src = str(body.get("source") or "").strip()[:300]
        if not src:
            raise Invalid("Say where the permission comes from (e.g. the campaign name, or 'DM from the creator').")
        f["source"] = src
    if "evidence" in body or not partial:
        f["evidence"] = str(body.get("evidence") or "").strip()[:1000]
    for k in ("granted", "expires"):
        if k in body or (not partial and k == "granted"):
            v = str(body.get(k) or "").strip()
            if v and not DATE_RE.match(v):
                raise Invalid("Dates look like 2026-12-31.")
            if k == "granted" and not v:
                v = _today()
            f[k] = v or None
    if "platforms" in body or not partial:
        plats = body.get("platforms") or []
        if not isinstance(plats, list) or any(p not in PUBLISH_PLATFORMS for p in plats):
            raise Invalid("Platforms can be tiktok, youtube and instagram.")
        f["platforms"] = json.dumps(sorted(set(plats)))
    if "editing" in body or not partial:
        f["editing"] = str(body.get("editing") or "").strip()[:1000]
    if "campaign_ids" in body or not partial:
        ids = body.get("campaign_ids") or []
        try:
            ids = sorted({int(i) for i in ids})
        except (TypeError, ValueError):
            raise Invalid("Pick valid campaigns.")
        for i in ids:
            if not db.q("SELECT id FROM campaigns WHERE id=? AND user_id=?", (i, user_id), one=True):
                raise Invalid("One of those campaigns no longer exists.")
        f["campaign_ids"] = json.dumps(ids)
    merged = dict(existing or {}, **f)
    if merged.get("basis") == "campaign" and not _list(merged.get("campaign_ids")):
        raise Invalid("A campaign authorisation needs at least one campaign. Add the campaign first, then pick it here.")
    if merged.get("granted") and merged.get("expires") and merged["expires"] < merged["granted"]:
        raise Invalid("The expiry date is before the date it was granted.")
    return f


def create(user_id, creator_id, body):
    f = _clean(body, user_id)
    rid = db.x("INSERT INTO permissions(user_id, creator_id, basis, source, evidence, granted, expires, platforms, "
               "editing, campaign_ids, status, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (user_id, creator_id, f["basis"], f["source"], f["evidence"], f["granted"], f.get("expires"),
                f["platforms"], f["editing"], f["campaign_ids"], "active", time.time()))
    sync(creator_id)
    return db.q("SELECT * FROM permissions WHERE id=?", (rid,), one=True)


def update(user_id, rec, body):
    f = _clean(body, user_id, partial=True, existing=rec)
    if body.get("status") in ("active", "revoked"):
        f["status"] = body["status"]
        f["revoked_at"] = time.time() if body["status"] == "revoked" else None
    if "expires" in f:
        f["expiry_notified"] = 0
    if f:
        db.x("UPDATE permissions SET " + ", ".join(f"{k}=?" for k in f) + " WHERE id=?", (*f.values(), rec["id"]))
    sync(rec["creator_id"])
    return db.q("SELECT * FROM permissions WHERE id=?", (rec["id"],), one=True)


def revoke_all(creator_id):
    db.x("UPDATE permissions SET status='revoked', revoked_at=? WHERE creator_id=? AND status='active'",
         (time.time(), creator_id))
    sync(creator_id)


def expiry_sweep(notify, today=None):
    """Warn once when a record is about to expire and once when it has expired. Returns how many notices were sent."""
    return 0            # no permission reminders any more (see check)
    today = today or _today()
    soon = (date.fromisoformat(today) + timedelta(days=WARN_DAYS)).isoformat()
    sent = 0
    rows = db.q("SELECT p.*, c.name AS cname FROM permissions p JOIN creators c ON c.id=p.creator_id "
                "WHERE p.status='active' AND p.expires IS NOT NULL AND p.expires != ''")
    for r in rows:
        level = 2 if r["expires"] < today else 1 if r["expires"] <= soon else 0
        if level > (r["expiry_notified"] or 0):
            if level == 2:
                notify(r["user_id"], f"Footage permission for {r['cname']} expired on {r['expires']}. "
                                     "ClipForge has stopped clipping and publishing their footage under it.", "#/creators")
            else:
                notify(r["user_id"], f"Footage permission for {r['cname']} expires on {r['expires']}.", "#/creators")
            db.x("UPDATE permissions SET expiry_notified=? WHERE id=?", (level, r["id"]))
            sent += 1
        if level == 2:
            sync(r["creator_id"], today)
    return sent
