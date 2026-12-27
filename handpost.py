"""The "Post by hand" page: every clip that went up on YouTube waits here for TikTok and Instagram, so you can download it,
copy its caption and post it yourself in those apps (no TikTok or Instagram connection needed).

A clip from a campaign also stays here until its posts are submitted to the campaign ("Submit to Content Rewards":
copies the post link and opens the campaign's submit page; you paste it there yourself).

A platform is finished for a clip once it has a posted job there (by hand, or by an upload if you ever connect it),
or you pressed "Skip".
"""
import json
import re
import time

import bufferpost
import campaigns
import censor
import db
import rules

PLATFORMS = (("tiktok", "TikTok", "https://www.tiktok.com/upload"),
             ("instagram", "Instagram", "https://www.instagram.com/"))
# both apps want paid clips labelled with their own switch: a hashtag such as #ad doesn't count
PAID = {"tiktok": "Paid clip: before you post, open More options > Content disclosure and turn on Branded content.",
        "instagram": "Paid clip: before you share, open More options and turn on Add paid partnership label."}
KEYS = tuple(p[0] for p in PLATFORMS)


def caption_text(clip):
    cap = json.loads(clip.get("cap") or "null") or {}
    main = censor.text((cap.get("main") or clip.get("title") or "").strip())
    tags = " ".join(filter(None, (censor.text("#" + t.lstrip("#")) for t in cap.get("tags") or [])))
    return main, tags, (main + ("\n\n" + tags if tags else "")).strip()


def caption_for(clip, plat, camp, required):
    """The caption for one app. TikTok and Instagram both take 5 hashtags at most: the campaign's own stay first."""
    full = caption_text(clip)[2]
    have = {t.lower() for t in re.findall(r"(?<!\w)#\w+", full)}
    missing = " ".join(dict.fromkeys(t for t in required if t.lower() not in have))
    if missing:
        full = f"{full}\n\n{missing}".strip()
    if plat == "instagram":             # the YouTube Shorts hashtags are misleading there
        off = [t for t in bufferpost.SHORTS_TAGS if t not in [r.lower() for r in required]]
        full = re.sub(r"[ \t]*(?<!\w)#\w+", lambda m: "" if m.group(0).strip().lower() in off else m.group(0), full)
        full = re.sub(r"\n[ \t]+", "\n", full).strip()
    return bufferpost.fit_caption(campaigns.tagged(camp, plat, full, 300), required)


def _status(user_id, clip_id, plat):
    r = db.q("SELECT status, url, created FROM publishes WHERE user_id=? AND clip_id=? AND platform=? "
             "AND status IN ('done','skipped') ORDER BY id DESC LIMIT 1", (user_id, clip_id, plat), one=True)
    return r


def items(user_id, include_done=False, limit=200):
    import guidelines
    rows = db.q("SELECT clip_id, MAX(created) AS yt_at, MAX(url) AS yt_url FROM publishes WHERE user_id=? "
                "AND platform='youtube' AND status='done' GROUP BY clip_id ORDER BY yt_at DESC LIMIT ?",
                (user_id, limit))
    seen = {r["clip_id"] for r in rows}
    # campaign posts still to submit (e.g. posted to TikTok first) show here too, even before YouTube
    rows = list(rows) + [{"clip_id": r["clip_id"], "yt_at": r["posted_at"], "yt_url": None, "off_yt": 1} for r in
                         db.q("SELECT clip_id, MAX(posted_at) AS posted_at FROM submissions WHERE user_id=? AND "
                              "status='posted' AND clip_id IS NOT NULL GROUP BY clip_id", (user_id,))
                         if r["clip_id"] not in seen]
    out = []
    for r in rows:
        c = db.get_clip(r["clip_id"], user_id)
        if not c or guidelines.reason(c):
            continue
        plats = {}
        camp, required = bufferpost._campaign_of(c["id"])
        proj = db.get_project(c["project_id"]) if camp else None
        for key, label, url in PLATFORMS:
            s = _status(user_id, c["id"], key)
            if not s and camp and not rules.platform_allowed(proj, key)[0]:
                continue                   # the campaign doesn't want it there
            plats[key] = {"label": label, "upload_url": url, "state": (s["status"] if s else "todo"),
                          "url": s["url"] if s else None, "at": s["created"] if s else None,
                          "caption": caption_for(c, key, camp, required), "paid": PAID[key] if camp else None}
        to_submit = campaigns.waiting_for_clip(user_id, c["id"])
        gone = not c.get("file") or bool(guidelines.refusal(c))     # refused: a slur can still be heard in it
        if gone:                           # its video left the Mac: nothing to post by hand, but it may still have to be submitted
            plats = {k: p for k, p in plats.items() if p["state"] != "todo"}
            if not to_submit:
                continue
        todo = any(p["state"] == "todo" for p in plats.values()) or bool(to_submit)
        if not todo and not include_done:
            continue
        main, tags, full = caption_text(c)
        out.append({"clip_id": c["id"], "title": c["title"], "has_thumb": bool(c.get("thumb")),
                    "youtube_url": r["yt_url"], "youtube_at": r["yt_at"], "on_youtube": not r.get("off_yt"), "caption": main, "tags": tags,
                    "caption_full": full, "platforms": plats, "todo": todo, "to_submit": to_submit,
                    "download": f"/media/clip/{c['id']}?dl=1" if not gone else None})
    return out


def waiting_count(user_id):
    return sum(1 for i in items(user_id))


def mark(user_id, clip_id, platform, action, url=""):
    """action: 'posted', 'skip' or 'undo'."""
    if platform not in KEYS:
        raise ValueError("Pick TikTok or Instagram.")
    if not db.get_clip(clip_id, user_id):
        raise LookupError("Clip not found.")
    url = (url or "").strip()[:500]
    if url and not url.startswith(("http://", "https://")):
        raise ValueError("The post link should start with https://")
    if action == "undo":
        db.x("DELETE FROM publishes WHERE user_id=? AND clip_id=? AND platform=? AND mode='by_hand' "
             "AND status IN ('done','skipped')", (user_id, clip_id, platform))
        return
    status, msg = ("done", "Posted by hand") if action == "posted" else ("skipped", "Skipped (not posting here)")
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, message, created, mode, updated) "
         "VALUES(?,?,?,?,?,?,?,?,?)", (clip_id, user_id, platform, status, url or None, msg, time.time(), "by_hand",
                                       time.time()))
    if action == "posted":
        campaigns.on_posted(user_id, clip_id, platform, url)
