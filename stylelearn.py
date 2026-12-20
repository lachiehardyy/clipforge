"""Learning which editing choices work, per kind of creator (streamer, podcast, IRL, other).

Every clip remembers how it was edited (clips.edit: its editing style, how many zooms, which sound effects, whether
two speaker colours were used) and its caption look and length. Once enough of your decisions (approve / reject) and
recorded views are in, each choice is compared with and without it, inside the same category only:

- sound effects that go with rejected or low-view clips are turned down (or off) for that category;
- heavy zooming that does worse than light zooming is toned down;
- a caption look you keep picking by hand that does clearly better becomes that category's default.

Nothing changes on a hunch: a choice needs at least MIN_EACH clips on both sides and a clear gap (20 points of approval
rate, or views 1.5x apart). A viral clip doesn't make its editing the formula; patterns over many clips do.
"""
import json
import statistics
import time

import db

MIN_EACH = 8
GAP = 0.20
VIEWS_RATIO = 1.5
_cache = {}


def _j(s, d=None):
    try:
        return json.loads(s) if s else d
    except Exception:
        return d


def rows(user_id, category=None):
    """Your decided or viewed clips that know how they were edited: [{edit, style, length, ok, views}]."""
    out = []
    try:
        import intel
        views = {}
        for r in intel.latest_performance(user_id):
            if r["views"] is not None:
                views[r["clip_id"]] = views.get(r["clip_id"], 0) + int(r["views"])
    except Exception:
        views = {}
    for r in db.q("SELECT c.id, c.edit, c.cap_style, c.t0, c.t1, c.jumpcut, c.decision FROM clips c "
                  "JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.edit IS NOT NULL", (user_id,)):
        e = _j(r["edit"], {}) or {}
        if category and e.get("category") != category:
            continue
        ok = {"approved": 1, "rejected": 0}.get(r["decision"])
        v = views.get(r["id"])
        if ok is None and v is None:
            continue
        length = (_j(r["jumpcut"], {}) or {}).get("length") or (r["t1"] - r["t0"])
        out.append({"edit": e, "style": r["cap_style"], "length": float(length or 0), "ok": ok, "views": v})
    return out


def _compare(items, has):
    """How clips with a choice did against clips without it. -> 'better' | 'worse' | None (not enough to tell)."""
    a = [x for x in items if has(x)]
    b = [x for x in items if not has(x)]
    da, db_ = [x["ok"] for x in a if x["ok"] is not None], [x["ok"] for x in b if x["ok"] is not None]
    va, vb = [x["views"] for x in a if x["views"] is not None], [x["views"] for x in b if x["views"] is not None]
    if len(va) >= MIN_EACH // 2 + 1 and len(vb) >= MIN_EACH // 2 + 1:        # views say the most, when there are enough
        ma, mb = statistics.median(va), statistics.median(vb)
        if ma >= VIEWS_RATIO * max(mb, 1):
            return "better"
        if mb >= VIEWS_RATIO * max(ma, 1):
            return "worse"
    if len(da) >= MIN_EACH and len(db_) >= MIN_EACH:
        ra, rb = sum(da) / len(da), sum(db_) / len(db_)
        if ra - rb >= GAP:
            return "better"
        if rb - ra >= GAP:
            return "worse"
    return None


def learn(user_id, category):
    """-> (recipe overrides, [plain notes on what was learned])"""
    import editstyle
    items = rows(user_id, category)
    base = editstyle.RECIPES.get(category) or editstyle.RECIPES["other"]
    over, notes = {}, []
    if len(items) < MIN_EACH:
        return over, notes
    if base["sfx_max"]:
        v = _compare(items, lambda x: bool(x["edit"].get("sfx")))
        if v == "worse":
            over["sfx_max"] = 0 if base["sfx_max"] <= 1 else 1
            notes.append("Clips with sound effects did worse, so fewer are used.")
        elif v == "better":
            notes.append("Clips with sound effects did better.")
    if base["zoom_max"] > 1:
        v = _compare(items, lambda x: int(x["edit"].get("zooms") or 0) >= 2)
        if v == "worse":
            over["zoom_max"] = 1
            over["zoom_z"] = round(max(1.04, base["zoom_z"] - 0.05), 2)
            notes.append("Clips with lots of zooming did worse, so zooms are lighter and rarer.")
        elif v == "better":
            notes.append("Clips with a few zooms did better than ones with almost none.")
    styles = {}
    for x in items:
        styles.setdefault(x["style"], []).append(x)
    default = base["caption"]
    for st, xs in styles.items():
        if st and st != default and len(xs) >= MIN_EACH and _compare(items, lambda x, st=st: x["style"] == st) == "better":
            over["caption"] = st
            notes.append(f"Clips with the '{st}' caption look did better, so it's now the default here.")
            break
    return over, notes


def overrides(user_id, category):
    """Recipe overrides for a category, from your results (cached for 10 minutes)."""
    k = (user_id, category)
    hit = _cache.get(k)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        over, _ = learn(user_id, category)
    except Exception:
        over = {}
    _cache[k] = (time.time(), over)
    return over


def insights(user_id):
    """Per category: how many clips, approval rate, median views, typical length of approved clips, what was learned."""
    import editstyle
    out = []
    for cat in editstyle.CATEGORIES:
        items = rows(user_id, cat)
        dec = [x["ok"] for x in items if x["ok"] is not None]
        views = [x["views"] for x in items if x["views"] is not None]
        good_len = [x["length"] for x in items if x["ok"] == 1 and x["length"]]
        over, notes = learn(user_id, cat) if items else ({}, [])
        out.append({"category": cat, "label": editstyle.LABELS[cat], "clips": len(items),
                    "approval": round(sum(dec) / len(dec), 2) if dec else None,
                    "median_views": int(statistics.median(views)) if views else None,
                    "approved_length": round(statistics.median(good_len), 1) if good_len else None,
                    "recipe": editstyle.recipe(cat, over), "learned": notes,
                    "needs": max(0, MIN_EACH - len(items))})
    return out
