"""Learning from your hand trims (and your approve / reject decisions).

What it can and can't do, plainly: the built-in AI is a small model that runs on the Mac. It is not retrained. What
changes is what ClipForge does around it:

  1. Cut points. Every time you move a clip's start or end, the cut ClipForge made and the one you chose are saved.
     Once there are a few of them, new clips start and end where you tend to put them: for that creator when there
     are enough of their clips, otherwise for that kind of clip (clip profile), otherwise across all your trims.
     The nudge is the typical (median) change you make, held back a little while there are only a few examples, never
     more than 8 seconds, and the clip is then snapped to whole sentences and kept at least the minimum length.
  2. Examples for the AI. The AI that rates each moment is shown a few clips you approved and a few you rejected
     (with your reason), so its second opinion leans towards what you pick.
  3. The scoring weights. After about 30 decisions the Viral Judge weights are refitted to your decisions (intel.py);
     a trimmed-and-approved clip counts as an approval of the trimmed cut.
"""
import json
import statistics
import time

import db

MIN_TRIMS = {"creator": 4, "profile": 4, "all": 5}
MAX_NUDGE = 8.0          # seconds, either way
SHRINK = 4.0             # with n trims the nudge is median * n / (n + SHRINK): cautious with few examples


def _j(s, d=None):
    try:
        return json.loads(s) if s else d
    except Exception:
        return d


def _profile_key(clip, project):
    try:
        import clip_profiles
        k = clip_profiles.for_project(project)
        if k and k != clip_profiles.AUTO:
            return k
    except Exception:
        pass
    jd = _j(clip.get("judge"), {}) or {}
    prof = jd.get("profile")
    k = (prof.get("key") if isinstance(prof, dict) else prof) or jd.get("best_fit")
    return k if isinstance(k, str) else None


# ---------------------------------------------------------------- recording

def record(clip, t0, t1, user_id=None):
    """Save a hand trim. `clip` is the row as it was before the change (its t0/t1 are ClipForge's cut, unless you had
    already trimmed it, in which case the first cut ClipForge made is kept as the reference)."""
    if abs(t0 - clip["t0"]) < 0.3 and abs(t1 - clip["t1"]) < 0.3:
        return None
    p = db.get_project(clip["project_id"]) or {}
    uid = user_id or p.get("user_id")
    now = time.time()
    row = db.q("SELECT * FROM trims WHERE clip_id=?", (clip["id"],), one=True)
    if row:
        db.x("UPDATE trims SET t0=?, t1=?, edits=edits+1, updated=? WHERE id=?", (t0, t1, now, row["id"]))
        return row["id"]
    return db.x("INSERT INTO trims(user_id, clip_id, project_id, creator_id, profile_key, auto_t0, auto_t1, t0, t1, "
                "edits, created, updated) VALUES(?,?,?,?,?,?,?,?,?,1,?,?)",
                (uid, clip["id"], clip["project_id"], p.get("creator_id"), _profile_key(clip, p), clip["t0"], clip["t1"],
                 t0, t1, now, now))


def _usable(user_id):
    """Trims on clips you didn't reject (a rejected clip's trim says little about where good clips start and end)."""
    return db.q("SELECT t.* FROM trims t LEFT JOIN clips c ON c.id=t.clip_id WHERE t.user_id=? "
                "AND COALESCE(c.decision,'') != 'rejected' ORDER BY t.id DESC LIMIT 300", (user_id,))


# ---------------------------------------------------------------- what the trims say

def _nudge(rows):
    n = len(rows)
    ds = statistics.median(r["t0"] - r["auto_t0"] for r in rows)
    de = statistics.median(r["t1"] - r["auto_t1"] for r in rows)
    k = n / (n + SHRINK)
    cap = lambda v: round(max(-MAX_NUDGE, min(MAX_NUDGE, v * k)), 1)
    return cap(ds), cap(de)


def offsets(user_id, creator_id=None, profile_key=None):
    """-> {"start": s, "end": s, "n": trims used, "scope": "creator"|"profile"|"all"} or None when there are too few."""
    rows = _usable(user_id)
    for scope, pick in (("creator", [r for r in rows if creator_id and r["creator_id"] == creator_id]),
                        ("profile", [r for r in rows if profile_key and r["profile_key"] == profile_key]),
                        ("all", rows)):
        if len(pick) >= MIN_TRIMS[scope]:
            ds, de = _nudge(pick)
            return {"start": ds, "end": de, "n": len(pick), "scope": scope}
    return None


def adjust_pick(c, user_id, creator_id, profile_key, words, lo=0.0, hi=None):
    """Move a picked moment's start and end by how you usually trim. Snapped to word edges here; the cut-point step
    after this snaps to whole sentences and enforces the minimum length. -> (pick, note or None)"""
    try:
        off = offsets(user_id, creator_id, profile_key)
    except Exception:
        return c, None
    if not off or (abs(off["start"]) < 0.5 and abs(off["end"]) < 0.5):
        return c, None
    t0, t1 = c["start"] + off["start"], c["end"] + off["end"]
    near = [w for w in (words or []) if c["start"] - 15 <= w["s"] <= c["end"] + 15]
    if near:
        if abs(off["start"]) >= 0.5:
            t0 = min(near, key=lambda w: abs(w["s"] - t0))["s"]
        if abs(off["end"]) >= 0.5:
            t1 = min(near, key=lambda w: abs(w["e"] - t1))["e"]
    t0 = max(lo or 0.0, t0)
    if hi:
        t1 = min(hi, t1)
    if t1 - t0 < 5 or (c.get("peak_t") is not None and not (t0 <= c["peak_t"] <= t1)):
        return c, None          # never cut the moment itself out
    ws = [w for w in (words or []) if w["s"] >= t0 - 0.05 and w["e"] <= t1 + 0.1]
    out = dict(c, start=round(t0, 2), end=round(t1, 2), dur=t1 - t0)
    if ws:
        out["words"], out["text"] = ws, " ".join(w["w"] for w in ws)
    where = {"creator": "this creator's clips", "profile": "clips like this", "all": "your clips"}[off["scope"]]
    sign = lambda v: ("+" if v > 0 else "−") + f"{abs(v):.1f} s"
    note = f"Cut moved the way you trim {where} (start {sign(off['start'])}, end {sign(off['end'])}, from {off['n']} trims)"
    return out, note


def summary(user_id):
    """For the dashboard: what your trims add up to so far, in plain English."""
    rows = _usable(user_id)
    n = len(rows)
    out = {"trims": n, "needed": MIN_TRIMS["all"], "start": None, "end": None, "lines": []}
    if not n:
        out["lines"].append("No hand trims yet. Each time you change a clip's start or end and approve it, ClipForge "
                            "learns where you like clips to start and end.")
        return out
    ds = statistics.median(r["t0"] - r["auto_t0"] for r in rows)
    de = statistics.median(r["t1"] - r["auto_t1"] for r in rows)
    out["start"], out["end"] = round(ds, 1), round(de, 1)
    word = lambda v, a, b: f"{abs(v):.1f} s {a}" if v <= -0.5 else f"{abs(v):.1f} s {b}" if v >= 0.5 else "about where ClipForge did"
    out["lines"].append(f"From {n} trim{'s' if n != 1 else ''}: you usually start clips "
                        f"{word(ds, 'earlier', 'later')} and end them {word(de, 'earlier', 'later')}.")
    if n < MIN_TRIMS["all"]:
        out["lines"].append(f"New clips start using this after {MIN_TRIMS['all']} trims ({MIN_TRIMS['all'] - n} to go).")
    else:
        off = offsets(user_id)
        if off:
            out["lines"].append(f"New clips are nudged by start {off['start']:+.1f} s and end {off['end']:+.1f} s (per creator once "
                                f"a creator has {MIN_TRIMS['creator']} trims of their own).")
    return out


# ---------------------------------------------------------------- examples for the AI

_ex = {"at": 0.0, "text": ""}


def examples_text(max_each=3, chars=220):
    """A few approved and rejected clips (yours), for the AI's prompt. Cached for 10 minutes."""
    now = time.time()
    if now - _ex["at"] < 600:
        return _ex["text"]
    text = ""
    try:
        first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)
        if first:
            # trimmed-then-approved clips first: they show exactly the cut you wanted
            ap = db.q("SELECT f.transcript FROM feedback f LEFT JOIN trims t ON t.clip_id=f.clip_id WHERE f.user_id=? AND "
                      "f.verdict='approved' AND f.transcript != '' ORDER BY (t.id IS NULL), f.id DESC LIMIT ?",
                      (first["id"], max_each))
            rj = db.q("SELECT transcript, reason FROM feedback WHERE user_id=? AND verdict='rejected' AND transcript != '' "
                      "ORDER BY id DESC LIMIT ?", (first["id"], max_each))
            cut = lambda s: " ".join((s or "").split())[:chars]
            if ap or rj:
                text = "\nFor reference, clips this person APPROVED:\n" + "".join(f'- "{cut(r["transcript"])}"\n' for r in ap) \
                    + "Clips they REJECTED (their reason):\n" \
                    + "".join(f'- "{cut(r["transcript"])}" ({(r["reason"] or "no reason")[:60]})\n' for r in rj) \
                    + "Score this moment the way this person would.\n"
                if len(ap) + len(rj) < 2:
                    text = ""
    except Exception:
        text = ""
    _ex.update(at=now, text=text)
    return text
