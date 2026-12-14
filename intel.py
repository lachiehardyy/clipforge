"""Social Intelligence: trends with a source and an expiry, Gen Z humour categories, recorded performance,
and a local ranker that learns from your decisions once there are enough of them.

Nothing here is invented. A trend is stored with where it came from and when it stops counting. Views and
earnings are only what you (or a connected platform) recorded. The ranker only exists after it has been trained on
real outcomes, and every set of weights is kept as a numbered scoring version you can compare and switch between.
"""
import json
import math
import random
import re
import time
from pathlib import Path

import db
import judge

DEFAULT_MIN_OUTCOMES = 30
GOOGLE_TTL = 48 * 3600            # a daily trending search stops counting after two days
MANUAL_TTL_DAYS = 30

# Gen Z / streamer humour. Each category: (label, what it means, pattern over the transcript)
HUMOUR = [
    ("chaos", "Chaotic / absurd", "Random, unhinged energy that makes no sense out of context",
     r"\b(chaos|chaotic|unhinged|random|what is happening|i can'?t even|why is (he|she|it|this)|bro what)\b"),
    ("rage", "Rage / tilt", "Losing it: yelling at the game, chat or life",
     r"\b(are you kidding|i'?m so (mad|done)|tilted|rage|this game|ridiculous|unbelievable|stop it)\b"),
    ("roast", "Roast / banter", "Playful insults and comebacks",
     r"\b(ratio|you'?re (so )?(bad|trash)|cooked|L ?\+|skill issue|roast|clown|get good)\b"),
    ("cringe", "Cringe / awkward", "Second-hand embarrassment and awkward silence",
     r"\b(cringe|awkward|embarrass\w*|oh no|why did i|that was weird)\b"),
    ("fail", "Fail / unlucky", "Things going wrong at the worst moment",
     r"\b(died|dead|lost (it|everything)|missed|threw|throwing|fail\w*|unlucky|oops)\b"),
    ("flex", "Win / flex", "Clutch plays, big wins, showing off",
     r"\b(clutch|let'?s go+|easy|ez|won|winning|cracked|goat(ed)?|first try)\b"),
    ("relatable", "Relatable", "Everyday things everyone has felt",
     r"\b(literally me|relatable|every time|we all|when you|nobody talks about)\b"),
    ("storytime", "Storytime", "A told story with a twist or punchline",
     r"\b(so one time|story ?time|true story|let me tell you|and then (he|she|they))\b"),
    ("wholesome", "Wholesome", "Kind, heartfelt or feel-good moments",
     r"\b(wholesome|love you|proud of|thank you so much|that'?s so sweet|made my day)\b"),
    ("reaction", "Big reaction", "Shock, disbelief, screaming",
     r"\b(no way|what the|oh my god|omg|bro+|holy|i'?m (screaming|crying|dying))\b"),
]
_HUMOUR_RX = [(k, label, desc, re.compile(rx, re.I)) for k, label, desc, rx in HUMOUR]


def humour(text):
    """Humour categories found in the words, strongest first. -> [{"key","label","hits"}]"""
    out = []
    for k, label, _d, rx in _HUMOUR_RX:
        n = len(rx.findall(text or ""))
        if n:
            out.append({"key": k, "label": label, "hits": n})
    return sorted(out, key=lambda x: -x["hits"])


# ---------------------------------------------------------------- trends

def sync_google(user_id, data_dir, geo="US"):
    """Record what scoring.get_trends fetched from Google Trends (its cache), with source, evidence and expiry."""
    cache = Path(data_dir) / "trends_cache.json"
    try:
        c = json.loads(cache.read_text())
    except Exception:
        return 0
    t = float(c.get("t") or 0)
    n = 0
    for term in c.get("terms") or []:
        term = str(term).strip().lower()[:80]
        if len(term) < 4:
            continue
        old = db.q("SELECT id FROM trends WHERE user_id=? AND term=? AND source='google_trends'", (user_id, term), one=True)
        ev = f"Google Trends daily trending searches ({c.get('geo') or geo}), fetched {time.strftime('%Y-%m-%d %H:%M', time.localtime(t))}"
        if old:
            db.update("trends", old["id"], evidence=ev, expires=t + GOOGLE_TTL, active=1, region=c.get("geo") or geo)
        else:
            db.x("INSERT INTO trends(user_id, term, category, source, evidence, region, added, expires, active) "
                 "VALUES(?,?,?,?,?,?,?,?,1)", (user_id, term, "topic", "google_trends", ev, c.get("geo") or geo, t, t + GOOGLE_TTL))
        n += 1
    return n


def add_trend(user_id, term, category="topic", evidence="", days=MANUAL_TTL_DAYS):
    term = re.sub(r"\s+", " ", str(term or "")).strip().lower()[:80]
    if len(term) < 2:
        raise ValueError("Type the trend, slang or topic (at least 2 letters).")
    if category not in ("topic", "slang", "humour", "format", "sound", "creator"):
        raise ValueError("Pick a category.")
    days = max(1, min(int(days or MANUAL_TTL_DAYS), 365))
    now = time.time()
    old = db.q("SELECT id FROM trends WHERE user_id=? AND term=? AND source='manual'", (user_id, term), one=True)
    if old:
        db.update("trends", old["id"], category=category, evidence=(evidence or "")[:300], expires=now + days * 86400, active=1)
        return old["id"]
    return db.x("INSERT INTO trends(user_id, term, category, source, evidence, added, expires, active) VALUES(?,?,?,?,?,?,?,1)",
                (user_id, term, category, "manual", (evidence or "Added by you")[:300], now, now + days * 86400))


def trend_json(r, now=None):
    now = now or time.time()
    state = "off" if not r["active"] else "expired" if r["expires"] and r["expires"] < now else "active"
    return {**{k: r[k] for k in ("id", "term", "category", "source", "evidence", "region", "added", "expires")}, "state": state}


def active_terms(user_id, now=None):
    now = now or time.time()
    return [r["term"] for r in db.q("SELECT term FROM trends WHERE user_id=? AND active=1 AND (expires IS NULL OR expires>?)",
                                    (user_id, now))]


# ---------------------------------------------------------------- performance

def record_performance(user_id, clip, body):
    def num(k, cast=int):
        v = body.get(k)
        if v in (None, ""):
            return None
        try:
            v = cast(v)
        except (TypeError, ValueError):
            raise ValueError(f"{k.replace('_', ' ').capitalize()} must be a number.")
        if v < 0:
            raise ValueError(f"{k.replace('_', ' ').capitalize()} can't be negative.")
        return v
    vals = {k: num(k) for k in ("views", "likes", "comments", "shares")}
    vals["watch_pct"] = num("watch_pct", float)
    vals["earnings"] = num("earnings", float)
    if all(v is None for v in vals.values()):
        raise ValueError("Enter at least one number (views, likes, earnings…).")
    if vals["watch_pct"] is not None and vals["watch_pct"] > 100:
        raise ValueError("Average watched must be a percent (0–100).")
    plat = body.get("platform") if body.get("platform") in ("tiktok", "youtube", "instagram", "other") else "other"
    j = _j(clip.get("judge")) or {}
    return db.x("INSERT INTO performance(user_id, clip_id, platform, url, views, likes, comments, shares, watch_pct, earnings, "
                "currency, note, source, judge_total, scoring_version, recorded) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (user_id, clip["id"], plat, str(body.get("url") or "")[:500], vals["views"], vals["likes"], vals["comments"],
                 vals["shares"], vals["watch_pct"], vals["earnings"], str(body.get("currency") or "USD")[:3].upper(),
                 str(body.get("note") or "")[:300], "manual", j.get("total"), j.get("version"), time.time()))


def latest_performance(user_id):
    """The newest record per clip and platform."""
    rows = db.q("SELECT * FROM performance WHERE user_id=? ORDER BY recorded DESC", (user_id,))
    seen, out = set(), []
    for r in rows:
        k = (r["clip_id"], r["platform"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


# ---------------------------------------------------------------- learned ranker

FEATURES = ("hook", "engagement", "viral", "trend")


def outcomes(user_id):
    """Labelled examples: your approve (1) / reject (0) decisions on clips that have a Viral Judge verdict."""
    rows = db.q("SELECT f.verdict, c.judge FROM feedback f JOIN clips c ON c.id=f.clip_id WHERE f.user_id=? "
                "AND f.verdict IN ('approved','rejected') AND c.judge IS NOT NULL", (user_id,))
    out = []
    for r in rows:
        j = _j(r["judge"]) or {}
        s = j.get("scores") or {}
        if all(k in s for k in FEATURES):
            out.append(([s[k] / 100 for k in FEATURES], 1 if r["verdict"] == "approved" else 0))
    return out


def _fit(xs, ys, steps=1500, lr=0.5, l2=0.01):
    w = [0.0] * len(xs[0])
    b = 0.0
    n = len(xs)
    for _ in range(steps):
        gw, gb = [0.0] * len(w), 0.0
        for x, y in zip(xs, ys):
            p = 1 / (1 + math.exp(-(sum(wi * xi for wi, xi in zip(w, x)) + b)))
            for i, xi in enumerate(x):
                gw[i] += (p - y) * xi
            gb += p - y
        w = [wi - lr * (g / n + l2 * wi) for wi, g in zip(w, gw)]
        b -= lr * gb / n
    return w, b


def _auc(scores, ys):
    pos = [s for s, y in zip(scores, ys) if y]
    neg = [s for s, y in zip(scores, ys) if not y]
    if not pos or not neg:
        return None
    wins = sum(1.0 if p > q else 0.5 if p == q else 0.0 for p in pos for q in neg)
    return round(wins / (len(pos) * len(neg)), 3)


def train(user_id, min_outcomes=DEFAULT_MIN_OUTCOMES, seed=7):
    """Fit the four Viral Judge weights to your decisions. Saved as a new scoring version; switched on only if it
    ranks your held-out decisions better than the spec weights. -> dict describing what happened."""
    data = outcomes(user_id)
    if len(data) < min_outcomes:
        return {"trained": False, "outcomes": len(data), "needed": min_outcomes,
                "message": f"Needs {min_outcomes} approved or rejected clips with a Viral Judge verdict; you have {len(data)}."}
    ys = [y for _, y in data]
    if sum(ys) in (0, len(ys)):
        return {"trained": False, "outcomes": len(data), "needed": min_outcomes,
                "message": "Needs both approvals and rejections to learn the difference."}
    rnd = random.Random(seed)
    idx = list(range(len(data)))
    rnd.shuffle(idx)
    cut = max(1, len(idx) // 4)
    test, tr = idx[:cut], idx[cut:]
    w, b = _fit([data[i][0] for i in tr], [data[i][1] for i in tr])
    pos = [max(0.0, x) for x in w]
    total = sum(pos)
    if total <= 0:
        return {"trained": False, "outcomes": len(data), "message": "Your decisions don't follow the four scores yet. Keep reviewing."}
    weights = {k: round(v / total, 3) for k, v in zip(FEATURES, pos)}
    spec = judge.WEIGHTS
    score = lambda wt, i: sum(wt[k] * data[i][0][n] for n, k in enumerate(FEATURES))
    auc_new = _auc([score(weights, i) for i in test], [data[i][1] for i in test])
    auc_spec = _auc([score(spec, i) for i in test], [data[i][1] for i in test])
    better = auc_new is not None and auc_spec is not None and auc_new > auc_spec + 0.01
    n = (db.q("SELECT COUNT(*) AS n FROM score_versions WHERE user_id=?", (user_id,), one=True) or {}).get("n", 0) + 1
    name = f"learned-{n}"
    metrics = {"auc_learned": auc_new, "auc_spec": auc_spec, "held_out": len(test), "approved": sum(ys), "rejected": len(ys) - sum(ys)}
    if better:
        db.x("UPDATE score_versions SET active=0 WHERE user_id=?", (user_id,))
    vid = db.x("INSERT INTO score_versions(user_id, name, kind, weights, trained_on, metrics, active, created) VALUES(?,?,?,?,?,?,?,?)",
               (user_id, name, "ranker", json.dumps(weights), len(data), json.dumps(metrics), 1 if better else 0, time.time()))
    return {"trained": True, "id": vid, "name": name, "weights": weights, "metrics": metrics, "active": better,
            "outcomes": len(data),
            "message": (f"{name} ranks your past decisions better than the standard weights, so it is now used for new clips."
                        if better else f"{name} was saved but isn't better than the standard weights yet, so the standard weights stay on.")}


def active_weights(user_id):
    """-> (weights, version name). The standard spec weights unless a learned version is switched on."""
    r = db.q("SELECT * FROM score_versions WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1", (user_id,), one=True)
    if r:
        try:
            w = json.loads(r["weights"])
            if set(w) == set(FEATURES):
                return w, r["name"]
        except Exception:
            pass
    return dict(judge.WEIGHTS), judge.SCORING_VERSION


def maybe_train(user_id, st):
    """Train once more outcomes have come in since the last version (called after each approve/reject)."""
    try:
        need = int(st.get("ranker_min_outcomes") or DEFAULT_MIN_OUTCOMES)
    except ValueError:
        need = DEFAULT_MIN_OUTCOMES
    if st.get("ranker_auto") == "0":
        return None
    n = len(outcomes(user_id))
    last = db.q("SELECT MAX(trained_on) AS n FROM score_versions WHERE user_id=?", (user_id,), one=True)["n"] or 0
    if n >= need and n >= last + 10:
        return train(user_id, need)
    return None


def compare(user_id):
    """How each scoring version's verdicts lined up with what actually happened (decisions and recorded views)."""
    perf = {r["clip_id"]: r for r in latest_performance(user_id) if r["views"] is not None}
    rows = db.q("SELECT c.id, c.title, c.judge, c.decision FROM clips c JOIN projects p ON p.id=c.project_id "
                "WHERE p.user_id=? AND c.judge IS NOT NULL", (user_id,))
    by = {}
    for r in rows:
        j = _j(r["judge"]) or {}
        v = j.get("version") or "unknown"
        b = by.setdefault(v, {"version": v, "clips": 0, "approved": 0, "rejected": 0, "pairs": []})
        b["clips"] += 1
        if r["decision"] in ("approved", "rejected"):
            b[r["decision"]] += 1
        if r["id"] in perf:
            b["pairs"].append((j.get("total") or 0, perf[r["id"]]["views"]))
    out = []
    for b in by.values():
        pairs = b.pop("pairs")
        b["with_views"] = len(pairs)
        b["rank_corr"] = _spearman(pairs) if len(pairs) >= 5 else None
        out.append(b)
    return out


def _spearman(pairs):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos
        return r
    a, b = ranks([p[0] for p in pairs]), ranks([p[1] for p in pairs])
    n = len(pairs)
    d2 = sum((x - y) ** 2 for x, y in zip(a, b))
    return round(1 - 6 * d2 / (n * (n * n - 1)), 3)


def _j(s):
    try:
        return json.loads(s) if s else None
    except Exception:
        return None
