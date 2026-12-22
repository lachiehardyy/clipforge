"""Instructions, campaigns, watermarks, rule checks, and learning from approve/reject.

Order of precedence for what the AI is told (all of it is joined, nothing is overwritten):
  instruction profile  ->  campaign instructions  ->  creator instructions  ->  notes typed for this one video
Saved instructions are never changed by learning; what was learned is kept separately and can be viewed or reset."""
import hashlib
import json
import re
import time
from datetime import date
from pathlib import Path

import db

DATA = None
POSITIONS = ("tl", "tc", "tr", "ml", "mc", "mr", "bl", "bc", "br")
PRIORITY_KEYS = {"laugh": "Funny / laughing moments", "react": "Big reactions", "conflict": "Arguments and drama",
                 "money": "Money, wins and losses"}
PRIORITY_MULT = {0: 0.6, 1: 1.0, 2: 1.5, 3: 2.0}
REJECT_REASONS = ["Not funny / not interesting", "Boring or too slow", "Needs too much context", "Bad start",
                  "Cuts off mid-sentence", "Off-topic for this creator", "Other"]


def init(data_dir):
    global DATA
    DATA = Path(data_dir)
    (DATA / "watermarks").mkdir(parents=True, exist_ok=True)


def _j(s, default):
    try:
        v = json.loads(s) if isinstance(s, str) else s
        return v if v is not None else default
    except Exception:
        return default


# ------------------------------------------------------------------ what applies to a creator / project

def context_for_creator(c):
    camp = db.q("SELECT * FROM campaigns WHERE id=? AND user_id=?", (c["campaign_id"], c["user_id"]), one=True) \
        if c.get("campaign_id") else None
    pid = c.get("profile_id") or (camp or {}).get("profile_id")
    prof = db.q("SELECT * FROM profiles WHERE id=? AND user_id=?", (pid, c["user_id"]), one=True) if pid else None
    return {"user_id": c["user_id"], "creator": c, "creator_id": c["id"], "campaign": camp, "campaign_id": (camp or {}).get("id"),
            "profile": prof, "profile_id": (prof or {}).get("id"), "extra": c.get("instructions") or "",
            "clip_profile": _clip_profile(None, c, camp)}


def context_for_project(p, user_id=None):
    c = db.q("SELECT * FROM creators WHERE id=?", (p.get("creator_id"),), one=True) if p.get("creator_id") else None
    uid = p["user_id"]
    camp = db.q("SELECT * FROM campaigns WHERE id=? AND user_id=?", (p.get("campaign_id"), uid), one=True) \
        if p.get("campaign_id") else None
    if not camp and c and c.get("campaign_id"):
        camp = db.q("SELECT * FROM campaigns WHERE id=? AND user_id=?", (c["campaign_id"], uid), one=True)
    pid = p.get("profile_id") or (c or {}).get("profile_id") or (camp or {}).get("profile_id")
    prof = db.q("SELECT * FROM profiles WHERE id=? AND user_id=?", (pid, uid), one=True) if pid else None
    # whose stream it is and what the campaign is called, for working out names (campaign videos have no creator row)
    who = {**(c or {"name": p.get("creator_name")}), "campaign_name": (camp or {}).get("name") or ""}
    return {"user_id": uid, "creator": c, "who": who, "source_title": p.get("title") or "", "creator_id": (c or {}).get("id"), "campaign": camp,
            "campaign_id": (camp or {}).get("id"), "profile": prof, "profile_id": (prof or {}).get("id"),
            "extra": (c or {}).get("instructions") or "", "clip_profile": _clip_profile(_j(p.get("options"), {}), c, camp)}


def _clip_profile(opts, creator, campaign):
    import clip_profiles
    return clip_profiles.resolve(opts, creator, campaign)


def _avoid_lines(text):
    return [f"Avoid {x.strip()}." for x in re.split(r"[\n;,]+", text or "") if x.strip()]


def brief_text(ctx, note=""):
    """All the written guidance that applies, as one block the clip finder reads."""
    parts = []
    prof, camp = ctx.get("profile"), ctx.get("campaign")
    if prof:
        parts += [prof.get("instructions") or ""] + _avoid_lines(prof.get("avoid"))
    if camp:
        parts += [camp.get("instructions") or ""] + _avoid_lines(camp.get("restrictions"))
    parts += [ctx.get("extra") or "", note or ""]
    return "\n".join(p.strip() for p in parts if p and p.strip())[:3000]


def priorities_for(ctx):
    pr = _j((ctx.get("profile") or {}).get("priorities"), {})
    return {k: int(v) for k, v in pr.items() if k in PRIORITY_KEYS and str(v).lstrip("-").isdigit()}


def project_options(user_id, ctx, note="", base=None):
    """Settings for a new project, with the campaign's length limits and the merged instructions applied."""
    o = {"target": 30, "count": 0, "layout": "auto", "captions": True, "dead_air": True, "range_start": 0, "range_end": 0,
         "language": "", "cards": True, **(base or {})}
    camp = ctx.get("campaign")
    if camp:
        lo, hi = camp.get("min_len") or 0, camp.get("max_len") or 0
        t = float(o["target"])
        if hi:
            t = min(t, hi * 0.8)
        if lo:
            t = max(t, lo * 1.15)
        if hi:
            t = min(t, hi * 0.9)
        o["target"] = round(max(8.0, t), 1)
        o["min_len"], o["max_len"] = lo or 0, hi or 0
    o["brief"] = brief_text(ctx, note or (base or {}).get("brief", ""))
    pr = priorities_for(ctx)
    if pr:
        o["priorities"] = pr
    return o


# ------------------------------------------------------------------ learning from approve / reject

_STOPW = set("the a an and or but so to of in on at it is that this was for with you i my me we he she they them just like "
             "yeah okay oh uh um know got get going go what when where who how not no yes do don't dont its it's i'm im "
             "be are have has had will would can could been then than there here now really very thing things one all "
             "your our their out up down about from if as by one two".split())


def _terms(text):
    return set(w for w in re.findall(r"[a-z][a-z']{3,}", (text or "").lower()) if w not in _STOPW)


def learned(user_id, creator_id=None, min_each=2):
    """What the approve/reject history suggests. Returns want/avoid terms, weight tweaks and plain-language notes.
    Only used when there are enough decisions; never writes to the saved instructions."""
    rows = db.q("SELECT * FROM feedback WHERE user_id=? ORDER BY id DESC LIMIT 400", (user_id,))
    if creator_id:
        mine = [r for r in rows if r["creator_id"] == creator_id]
        if len(mine) >= 6:
            rows = mine
    ap = [r for r in rows if r["verdict"] == "approved"]
    rj = [r for r in rows if r["verdict"] == "rejected"]
    out = {"approved": len(ap), "rejected": len(rj), "want": [], "avoid": [], "weights": None, "notes": [], "reasons": {}}
    for r in rj:
        k = (r["reason"] or "Other").strip() or "Other"
        out["reasons"][k] = out["reasons"].get(k, 0) + 1
    if len(ap) < min_each and len(rj) < min_each:
        out["notes"].append("Not enough approved or rejected clips yet. Approve or reject at least a few and ClipForge "
                            "will start to adjust.")
        return out
    from collections import Counter
    ca, cr = Counter(), Counter()
    for r in ap:
        ca.update(_terms(r["transcript"]))
    for r in rj:
        cr.update(_terms(r["transcript"]))
    na, nr = max(len(ap), 1), max(len(rj), 1)
    want, avoid = [], []
    for w in set(ca) | set(cr):
        a, b = ca[w], cr[w]
        pa, pb = (a + 0.5) / (na + 1), (b + 0.5) / (nr + 1)
        if a >= min_each and pa > 2.2 * pb:
            want.append((pa - pb, w))
        elif b >= min_each and pb > 2.2 * pa:
            avoid.append((pb - pa, w))
    out["want"] = [w for _, w in sorted(want, reverse=True)[:12]]
    out["avoid"] = [w for _, w in sorted(avoid, reverse=True)[:12]]
    if out["want"]:
        out["notes"].append("Clips you approve often mention: " + ", ".join(out["want"][:8]) + ".")
    if out["avoid"]:
        out["notes"].append("Clips you reject often mention: " + ", ".join(out["avoid"][:8]) + ".")
    # which sub-score separates the clips you like from the ones you don't
    def avg(rs, k):
        v = [(_j(r["subs"], {}) or {}).get(k) for r in rs]
        v = [x for x in v if isinstance(x, (int, float))]
        return sum(v) / len(v) if v else None
    if len(ap) >= 3 and len(rj) >= 3:
        from scoring import WEIGHTS
        w = dict(WEIGHTS)
        for k, nice in (("hook", "Hook"), ("flow", "Flow"), ("value", "Value"), ("trend", "Trend")):
            a, b = avg(ap, k), avg(rj, k)
            if a is not None and b is not None and a - b >= 8:
                w[k] *= 1.25
                out["notes"].append(f"Your approved clips score higher on {nice} ({a:.0f} vs {b:.0f}), so {nice} now counts a bit more.")
        s = sum(w.values())
        out["weights"] = {k: v / s for k, v in w.items()}
    top = sorted(out["reasons"].items(), key=lambda kv: -kv[1])[:3]
    if top:
        out["notes"].append("Most common reasons you reject: " + "; ".join(f"{k} ({n})" for k, n in top) + ".")
    return out


def apply_learning(brief, user_id, creator_id=None, avoid=True):
    """Add learned terms/weights to a parsed brief (a copy of what the instructions said, not a replacement).
    avoid=False leaves out the words your rejected clips have in common."""
    L = learned(user_id, creator_id)
    if not avoid:
        L = {**L, "avoid": []}
    have = set(brief.get("want", [])) | set(brief.get("avoid", []))
    brief["want"] = list(brief.get("want", [])) + [w for w in L["want"] if w not in have]
    brief["avoid"] = list(brief.get("avoid", [])) + [w for w in L["avoid"] if w not in have]
    if L["weights"]:
        brief["weights"] = L["weights"]
    brief["_learned"] = bool(L["want"] or L["avoid"] or L["weights"])
    return brief


def record_feedback(clip, user_id, verdict, reason=""):
    p = db.get_project(clip["project_id"])
    db.x("DELETE FROM feedback WHERE clip_id=?", (clip["id"],))
    if verdict in ("approved", "rejected"):
        db.x("INSERT INTO feedback(user_id, clip_id, creator_id, verdict, reason, transcript, subs, score, created) "
             "VALUES(?,?,?,?,?,?,?,?,?)",
             (user_id, clip["id"], (p or {}).get("creator_id"), verdict, (reason or "")[:300],
              (clip.get("transcript") or "")[:4000], clip.get("subs") or "{}", clip.get("score"), time.time()))
    db.update("clips", clip["id"], decision=verdict if verdict in ("approved", "rejected") else None,
              decided=time.time() if verdict in ("approved", "rejected") else None,
              mine=1, let_go=None, let_go_why=None)       # your call now: the AI neither removes it nor rewrites its hook
    if verdict == "rejected":
        try:      # its video goes in about 15 minutes (Settings > Storage & speed), not at the next routine tidy-up
            import threading
            import storage
            mins = float(storage.settings().get("rejected_keep_minutes") or 15)
            if mins > 0:
                t = threading.Timer(mins * 60 + 5, storage.tidy)
                t.daemon = True
                t.start()
        except Exception:
            pass
    if verdict != "rejected" and clip.get("cleared") and clip.get("cleared_why") in ("rejected", "let_go"):
        # changed your mind about a rejected (or taken out) clip whose video was removed to save space: make it again
        import pipeline
        db.update("clips", clip["id"], cleared=None, cleared_why=None, status="queued")
        pipeline.submit(pipeline.render_clip_row, clip["id"])


# ------------------------------------------------------------------ watermarks

def font_path():
    for f in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf",
              "/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "C:/Windows/Fonts/arialbd.ttf"):
        if Path(f).exists():
            return f
    return None


def text_png(text, color="#ffffff"):
    """A transparent PNG of the text (white with a soft dark edge), cached by content."""
    from PIL import Image, ImageDraw, ImageFont
    text = re.sub(r"\s+", " ", text or "").strip()[:60] or " "
    key = hashlib.sha1((text + color).encode()).hexdigest()[:12]
    out = DATA / "watermarks" / f"text_{key}.png"
    if out.exists():
        return out
    fp = font_path()
    font = ImageFont.truetype(fp, 96) if fp else ImageFont.load_default(size=96)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    l, t, r, b = probe.textbbox((0, 0), text, font=font, stroke_width=5)
    im = Image.new("RGBA", (r - l + 24, b - t + 24), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((12 - l, 12 - t), text, font=font, fill=color, stroke_width=5, stroke_fill=(0, 0, 0, 200))
    im.save(out)
    return out


def _wm_row(user_id, wid):
    return db.q("SELECT * FROM watermarks WHERE id=? AND user_id=?", (wid, user_id), one=True) if wid else None


def watermark_spec(clip, project):
    """What to burn into this clip, or None. Clip choice (on / off / its own tweaks) beats creator, which beats campaign."""
    uid = project["user_id"]
    ctx = context_for_project(project)
    ov = _j(clip.get("wm"), None)
    row = None
    if ov and ov.get("mode") == "off":
        return None
    if ov and ov.get("mode") == "on" and ov.get("id"):
        row = _wm_row(uid, ov["id"])
    if row is None and not (ov and ov.get("mode") == "on"):
        wid = (ctx["creator"] or {}).get("watermark_id") or (ctx["campaign"] or {}).get("watermark_id")
        row = _wm_row(uid, wid)
    if row is None or not row["enabled"]:
        return None
    ov = ov or {}
    spec = {"id": row["id"], "size": row["size"], "pos": row["pos"], "opacity": row["opacity"],
            "start": row["start"], "duration": row["duration"]}
    for k in ("size", "pos", "opacity", "start", "duration"):
        if ov.get(k) is not None:
            spec[k] = ov[k]
    if row["kind"] == "text":
        spec["path"] = str(text_png(row["text"]))
    else:
        f = DATA / (row["file"] or "")
        if not row["file"] or not f.exists():
            return None
        spec["path"] = str(f)
    spec["pos"] = spec["pos"] if spec["pos"] in POSITIONS else "tr"
    spec["size"] = min(max(float(spec["size"] or 0.25), 0.05), 0.9)
    spec["opacity"] = min(max(float(spec["opacity"] if spec["opacity"] is not None else 0.8), 0.05), 1.0)
    spec["start"] = max(0.0, float(spec["start"] or 0))
    spec["duration"] = max(0.0, float(spec["duration"] or 0))
    return spec


# ------------------------------------------------------------------ campaign checks

def _hashtags(s):
    return [("#" + t.lstrip("#")).lower() for t in re.split(r"[\s,]+", s or "") if t.strip("#")]


def apply_campaign_to_caps(cap, ctx):
    """Required hashtags go first and the attribution line is added, so the caption you copy already follows the rules."""
    camp = ctx.get("campaign")
    if not camp or not cap:
        return cap
    req = _hashtags(camp.get("hashtags"))
    have = [h for h in (cap.get("tags") or [])]
    low = {h.lower() for h in have}
    cap["tags"] = [h for h in req if h not in low] + have
    if camp.get("attribution"):
        cap["attribution"] = camp["attribution"].strip()
    return cap


def validate_clip(clip, project):
    """Check a rendered clip against its campaign. -> (qa, checks). qa is 'pass', 'fail' or 'none' (no rules apply).
    Rules that can't be measured by a program (editing style, content restrictions) are listed for you to confirm."""
    ctx = context_for_project(project)
    camp, cr = ctx["campaign"], ctx["creator"]
    checks = []

    def add(label, ok, detail="", kind="auto"):
        checks.append({"label": label, "ok": ok, "detail": detail, "kind": kind})

    dur = (clip["t1"] - clip["t0"]) if clip.get("t1") is not None else None
    jc = _j(clip.get("jumpcut"), None)
    if dur is not None and jc and jc.get("length"):
        dur = float(jc["length"])           # dead air was cut out: what counts is how long the finished clip is
    add("Vertical 9:16, 1080x1920", (clip.get("w"), clip.get("h")) == (1080, 1920),
        f"{clip.get('w')}x{clip.get('h')}")
    if camp:
        lo, hi = camp.get("min_len") or 0, camp.get("max_len") or 0
        if lo or hi:
            ok = (not lo or dur >= lo - 0.3) and (not hi or dur <= hi + 0.3)
            add(f"Length {int(lo) if lo else 0}–{int(hi) if hi else 'any'} s", ok, f"{dur:.0f} s")
        today = date.today().isoformat()
        if camp.get("start_date") and today < camp["start_date"]:
            add("Campaign has started", False, f"starts {camp['start_date']}")
        if camp.get("end_date") and today > camp["end_date"]:
            add(ENDED, False, f"ended {camp['end_date']}")
        if camp.get("watermark_id") or (cr or {}).get("watermark_id"):
            spec = watermark_spec(clip, project)
            add("Required watermark applied", spec is not None and bool(clip.get("used") is not None),
                "on" if spec else "off. Turn it on in Watermark, then re-render")
        cap = _j(clip.get("cap"), None)
        req = _hashtags(camp.get("hashtags"))
        if req:
            have = {h.lower() for h in ((cap or {}).get("tags") or [])}
            miss = [h for h in req if h not in have]
            add("Required hashtags in caption", not miss, ("missing " + " ".join(miss)) if miss else " ".join(req))
        if camp.get("attribution"):
            add("Attribution in caption", bool((cap or {}).get("attribution")), camp["attribution"][:80])
        for label, txt in (("Editing requirement", camp.get("editing")), ("Content restriction", camp.get("restrictions"))):
            if txt and txt.strip():
                add(label + " (check by eye)", True, txt.strip()[:160], "manual")
    if not camp and not cr:
        return "none", checks
    bad = [c for c in checks if c["kind"] == "auto" and not c["ok"]]
    return ("fail" if bad else "pass"), checks


ENDED = "Campaign still running"        # the check that fails once a campaign is over


def broken_rules(clip):
    """Labels of the campaign rules a clip breaks. A campaign that has ended isn't one: its rules no longer apply, and
    the clip can still go up on your channel like any other (it just isn't submitted)."""
    if clip.get("qa") != "fail":
        return []
    try:
        checks = json.loads(clip.get("checks") or "[]")
    except ValueError:
        checks = []
    bad = [x.get("label") or "a campaign rule" for x in checks if x.get("ok") is False]
    if ENDED in bad:
        return [b for b in bad if b.startswith("Vertical")]
    return bad or ["a campaign rule"]


def platform_allowed(project, platform):
    """Publishing target vs the campaign's allowed platforms ('youtube' or 'tiktok'). -> (ok, message)."""
    camp = context_for_project(project)["campaign"]
    plats = _hashtags_free(camp.get("platforms")) if camp else []
    if plats and platform not in plats:
        return False, f"The campaign '{camp['name']}' only allows: {', '.join(plats)}."
    return True, ""


def _hashtags_free(s):
    out = []
    for t in re.split(r"[\s,]+", (s or "").lower()):
        t = t.strip()
        if t in ("shorts", "youtube shorts", "youtubeshorts", "yt"):
            t = "youtube"
        if t in ("youtube", "tiktok", "instagram"):
            out.append(t)
    return out
