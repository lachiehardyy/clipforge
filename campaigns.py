"""Content Rewards campaign manager: read a campaign brief, score how well a clip matches it, track submissions
with their submit-within timer, and track earnings.

ClipForge never joins a campaign, accepts terms or submits anything on a campaign site for you. There is no public
API for these campaign platforms that ClipForge uses; "joined" and "submitted" are things you tell it you did.
Earnings are either what you recorded, or a clearly labelled estimate from recorded views and the campaign's CPM.
"""
import json
import re
import time

import db

SUBMIT_MINUTES = 30
STATUSES = ("planned", "posted", "submitted", "approved", "rejected", "paid")
PLATFORM_WORDS = {"tiktok": r"tik ?tok", "youtube": r"youtube|yt shorts|shorts", "instagram": r"instagram|reels|\big\b"}


def _num(s):
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return None


def analyse_brief(text):
    """Pull the rules out of a pasted brief. Only reports what the text says, with the line it came from.
    -> {"found": {field: value}, "evidence": {field: line}, "dos": [...], "donts": [...], "summary": str}"""
    t = text or ""
    found, ev = {}, {}
    lines = [ln.strip(" -•*\t") for raw in t.splitlines() for ln in re.split(r"(?<=[.!?])\s+(?=[A-Z#@])", raw) if ln.strip()]

    def keep(field, value, line):
        if field not in found and value not in (None, "", []):
            found[field] = value
            ev[field] = line[:200]

    for ln in lines:
        low = ln.lower()
        m = re.search(r"\$\s?(\d+(?:[.,]\d+)?)\s*(?:per|/|for every)\s*(?:1,?000|1k|thousand)\s*views|(\d+(?:[.,]\d+)?)\s*(?:usd|\$)?\s*cpm|cpm[^0-9$]*\$?\s?(\d+(?:[.,]\d+)?)", low)
        if m:
            keep("cpm", _num(next(g for g in m.groups() if g)), ln)
            keep("payout_type", "cpm", ln)
        m = re.search(r"(?:budget|pool|total)[^0-9$]*\$\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?", low)
        if m:
            v = _num(m.group(1))
            keep("budget", v * 1000 if m.group(2) and v else v, ln)
        m = re.search(r"(?:flat|fixed|per (?:clip|video|post))[^0-9$]*\$\s?(\d[\d,]*(?:\.\d+)?)|\$\s?(\d[\d,]*(?:\.\d+)?)\s*(?:flat|per (?:clip|video|post))", low)
        if m:
            keep("flat_fee", _num(m.group(1) or m.group(2)), ln)
        m = re.search(r"(\d{1,3})\s*(?:-|–|to)\s*(\d{1,3})\s*(?:s\b|sec|seconds)", low)
        if m:
            keep("min_len", float(m.group(1)), ln)
            keep("max_len", float(m.group(2)), ln)
        else:
            m = re.search(r"(?:at least|minimum|min\.?|longer than)\s*(\d{1,3})\s*(?:s\b|sec|seconds)", low)
            if m:
                keep("min_len", float(m.group(1)), ln)
            m = re.search(r"(?:under|max(?:imum)?\.?|no longer than|up to|shorter than)\s*(\d{1,3})\s*(?:s\b|sec|seconds)", low)
            if m:
                keep("max_len", float(m.group(1)), ln)
        tags = re.findall(r"#\w{2,40}", ln)
        if tags:
            found.setdefault("hashtags", [])
            for tg in tags:
                if tg.lower() not in [x.lower() for x in found["hashtags"]]:
                    found["hashtags"].append(tg)
            ev.setdefault("hashtags", ln[:200])
        plats = [p for p, rx in PLATFORM_WORDS.items() if re.search(rx, low)]
        if plats and re.search(r"platform|post (?:on|to)|allowed|accepted|only", low):
            keep("platforms", plats, ln)
        m = re.search(r"(?:tag|mention|credit|@)\s*(@[\w.]{2,30})", ln, re.I) or re.search(r"(@[\w.]{2,30})", ln)
        if m and re.search(r"tag|mention|credit|caption|bio", low):
            keep("attribution", m.group(1), ln)
        m = re.search(r"(?:deadline|ends?|until|closes?)\D{0,20}(20\d\d-\d\d-\d\d)", low)
        if m:
            keep("end_date", m.group(1), ln)
        if re.search(r"watermark", low):
            keep("watermark_required", not re.search(r"no watermark|without (?:a )?watermark|don'?t (?:add|use) (?:a )?watermark", low), ln)
        m = re.search(r"submit\w*\s+within\s+(\d{1,3})\s*(min|minute|hour|hr)", low)
        if m:
            keep("submit_minutes", int(m.group(1)) * (60 if m.group(2).startswith(("h",)) else 1), ln)
    dos = [ln for ln in lines if re.match(r"^(do|must|should|include|make sure|use|always)\b", ln, re.I)][:8]
    donts = [ln for ln in lines if re.match(r"^(don'?t|do not|no |never|avoid|not allowed)", ln, re.I)][:8]
    bits = []
    if "cpm" in found:
        bits.append(f"pays about ${found['cpm']:g} per 1,000 views")
    if "flat_fee" in found:
        bits.append(f"${found['flat_fee']:g} per clip")
    if "min_len" in found or "max_len" in found:
        hi = found.get("max_len")
        bits.append(f"clips {found.get('min_len', 0):g}–{f'{hi:g}' if hi else 'any'} s")
    if found.get("platforms"):
        bits.append("on " + ", ".join(found["platforms"]))
    summary = ("The brief " + ", ".join(bits) + ".") if bits else "No payout, length or platform rules were found in the text."
    return {"found": found, "evidence": ev, "dos": dos, "donts": donts, "summary": summary,
            "note": "Read from the brief text only. Check it against the campaign page before you join."}


def money(c):
    """What the campaign pays, in words, and whether there is enough information to estimate earnings."""
    cur = c.get("currency") or "USD"
    pt = c.get("payout_type") or "none"
    parts = []
    if pt in ("cpm", "flat_plus_cpm") and c.get("cpm"):
        parts.append(f"{cur} {c['cpm']:g} per 1,000 views")
    if pt in ("flat", "flat_plus_cpm") and c.get("flat_fee"):
        parts.append(f"{cur} {c['flat_fee']:g} per accepted clip")
    return {"text": " + ".join(parts) or "Payout not entered", "can_estimate": bool(parts)}


def estimate(c, views):
    if views is None:
        return None
    pt = c.get("payout_type") or "none"
    v = 0.0
    if pt in ("cpm", "flat_plus_cpm") and c.get("cpm"):
        v += views / 1000 * float(c["cpm"])
    if pt in ("flat", "flat_plus_cpm") and c.get("flat_fee"):
        v += float(c["flat_fee"])
    return round(v, 2) if v else None


def match(clip, camp):
    """How well a clip fits a campaign, out of 100, with the reason for every point given or taken."""
    j = _j(clip.get("judge")) or {}
    items = []

    def add(label, pts, got, detail):
        items.append({"label": label, "max": pts, "got": round(got), "detail": detail})

    dur = (clip.get("t1") or 0) - (clip.get("t0") or 0)
    lo, hi = camp.get("min_len") or 0, camp.get("max_len") or 0
    if lo or hi:
        ok = (not lo or dur >= lo - 0.3) and (not hi or dur <= hi + 0.3)
        add("Length", 20, 20 if ok else 0, f"{dur:.0f} s; campaign wants {lo or 0:g}–{hi or 'any'} s")
    else:
        add("Length", 20, 20 if 15 <= dur <= 90 else 10, f"{dur:.0f} s; the campaign sets no limit")
    add("Clip strength (Viral Judge)", 35, 0.35 * (j.get("total") or clip.get("score") or 0),
        f"{j.get('total') or clip.get('score') or 0}/100")
    brief = " ".join(str(camp.get(k) or "") for k in ("brief", "instructions", "editing", "name")).lower()
    words = {w for w in re.findall(r"[a-z]{4,}", brief)} - _STOP
    text = (clip.get("transcript") or "").lower()
    hits = sorted({w for w in words if re.search(r"\b" + re.escape(w) + r"\b", text)})
    add("Matches the brief's topics", 20, min(20, len(hits) * 5), ", ".join(hits[:6]) if hits else "no brief words said in the clip")
    cap = _j(clip.get("cap")) or {}
    req = [t.lower() for t in re.findall(r"#\w+", camp.get("hashtags") or "")]
    if req:
        have = {("#" + t.lstrip("#")).lower() for t in cap.get("tags") or []}
        miss = [t for t in req if t not in have]
        add("Required hashtags", 10, 10 * (len(req) - len(miss)) / len(req), "missing " + " ".join(miss) if miss else "all there")
    else:
        add("Required hashtags", 10, 10, "none required")
    bad = [r for r in re.split(r"[\n,;]+", (camp.get("restrictions") or "").lower()) if r.strip()]
    hit_bad = [r.strip() for r in bad if any(w in text for w in re.findall(r"[a-z]{5,}", r))]
    add("Avoids restricted content", 15, 0 if hit_bad else 15, ("may break: " + hit_bad[0][:80]) if hit_bad else "nothing restricted found in the words")
    total = int(round(sum(i["got"] for i in items)))
    return {"score": max(0, min(100, total)), "items": items,
            "note": "A fit estimate from the clip's words, length and caption. The campaign decides what it accepts."}


_STOP = set("that this with have from your they their there about would should could clips clip video videos must "
            "make sure post posts posting content creator creators campaign views view only also into just more than "
            "when what will been were them then each every other these those some such".split())


# ---------------------------------------------------------------- submissions and the submit-within timer

def submission_json(r, camp=None, now=None):
    now = now or time.time()
    left = (r["submit_by"] - now) if r["submit_by"] and r["status"] == "posted" else None
    est = estimate(camp, r["views"]) if camp else None
    return {**{k: r[k] for k in ("id", "campaign_id", "clip_id", "platform", "post_url", "status", "posted_at", "submit_by",
                                 "submitted_at", "views", "earnings", "paid_at", "note", "created")},
            "seconds_left": int(left) if left is not None else None, "overdue": left is not None and left < 0,
            "estimated_earnings": est, "submit_page": submit_page(camp) if camp else None}


def submit_page(camp):
    """Where "Submit to Content Rewards" takes you: the campaign's submit page, or else its campaign link."""
    for k in ("submit_url", "url"):
        u = ((camp.get(k) if hasattr(camp, "get") else None) or "").strip()
        if u.startswith(("http://", "https://")):
            return u
    return None


def on_posted(user_id, clip_id, platform, url=None, when=None):
    """A clip went up (uploaded by ClipForge, or you pressed "I posted it"). If its video came from a campaign, track it
    as a submission waiting to be sent in, with the post link and the submit-within timer running.
    Returns the submission id, or None when the clip has no campaign. Never submits anything anywhere itself."""
    r = db.q("SELECT p.campaign_id FROM clips c JOIN projects p ON p.id=c.project_id WHERE c.id=? AND p.user_id=?",
             (clip_id, user_id), one=True)
    camp = db.q("SELECT * FROM campaigns WHERE id=? AND user_id=?", (r["campaign_id"], user_id), one=True) \
        if r and r["campaign_id"] else None
    if not camp:
        return None
    url = (url or "").strip()[:500] or None
    if url and not url.startswith(("http://", "https://")):
        url = None
    s = db.q("SELECT * FROM submissions WHERE campaign_id=? AND clip_id=? AND (platform=? OR platform IS NULL) "
             "ORDER BY platform IS NULL, id LIMIT 1", (camp["id"], clip_id, platform), one=True)
    if s and s["status"] not in ("planned", "posted"):
        if url and not s["post_url"]:
            db.update("submissions", s["id"], post_url=url)
        return s["id"]                      # already submitted (or further along): leave it be
    if not s:
        sid = db.x("INSERT INTO submissions(user_id, campaign_id, clip_id, platform, post_url, status, created) "
                   "VALUES(?,?,?,?,?,?,?)", (user_id, camp["id"], clip_id, platform, url, "planned", time.time()))
        s = db.q("SELECT * FROM submissions WHERE id=?", (sid,), one=True)
    f = {"platform": platform}
    if url:
        f["post_url"] = url
    db.update("submissions", s["id"], **f)
    if s["status"] == "planned":
        mark_posted(s["id"], camp, when)
    return s["id"]


def waiting_for_clip(user_id, clip_id):
    """Submissions for this clip that are posted but not sent in yet, with where to send them."""
    out = []
    for r in db.q("SELECT s.*, c.name AS cname, c.submit_url, c.url, c.submit_minutes FROM submissions s "
                  "JOIN campaigns c ON c.id=s.campaign_id WHERE s.user_id=? AND s.clip_id=? AND s.status='posted' "
                  "ORDER BY s.id", (user_id, clip_id)):
        out.append({**submission_json(r, None), "campaign": r["cname"], "submit_page": submit_page(r)})
    return out


def mark_posted(sub_id, camp, when=None):
    when = when or time.time()
    mins = int(camp.get("submit_minutes") or SUBMIT_MINUTES)
    db.update("submissions", sub_id, status="posted", posted_at=when, submit_by=when + mins * 60, reminded=0)


def reminder_sweep(notify, now=None):
    """Remind once at 10 minutes left and once when the window closes. Called every minute by the monitor."""
    now = now or time.time()
    for r in db.q("SELECT s.*, c.name AS cname FROM submissions s JOIN campaigns c ON c.id=s.campaign_id "
                  "WHERE s.status='posted' AND s.submit_by IS NOT NULL"):
        left = r["submit_by"] - now
        if r["reminded"] < 1 and 0 < left <= 600:
            notify(r["user_id"], f"Submit your clip to '{r['cname']}' within {max(1, int(left // 60))} minutes.", "#/handpost")
            db.update("submissions", r["id"], reminded=1)
        elif r["reminded"] < 2 and left <= 0:
            notify(r["user_id"], f"The submit window for your clip in '{r['cname']}' has closed. Submit as soon as you can.",
                   "#/handpost")
            db.update("submissions", r["id"], reminded=2)


def earnings(user_id):
    """Recorded earnings and estimates per campaign."""
    out = []
    for c in db.q("SELECT * FROM campaigns WHERE user_id=? ORDER BY id", (user_id,)):
        subs = db.q("SELECT * FROM submissions WHERE campaign_id=?", (c["id"],))
        rec = sum(s["earnings"] or 0 for s in subs)
        est = sum(estimate(c, s["views"]) or 0 for s in subs if s["earnings"] is None)
        out.append({"campaign_id": c["id"], "name": c["name"], "currency": c["currency"] or "USD", "submissions": len(subs),
                    "approved": sum(1 for s in subs if s["status"] in ("approved", "paid")),
                    "paid": sum(1 for s in subs if s["status"] == "paid"),
                    "recorded": round(rec, 2), "estimated_unrecorded": round(est, 2) if est else None,
                    "views": sum(s["views"] or 0 for s in subs), "budget": c["budget"]})
    return out


def _j(s):
    try:
        return json.loads(s) if s else None
    except Exception:
        return None
