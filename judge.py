"""Viral Judge and Hook Detector.

Takes a moment that the scoring engine (or the stream-first agents) already scored and gives it the final verdict
the dashboard shows: four category scores with the spec weights (hook 40, engagement 25, viral 20, trend 15),
a plain-language reason for each, the strongest hook line, the recommended length, layout and caption style,
who it appeals to, its weaknesses, and a Publish / Review / Reject recommendation.

It is an estimate built from what is said, how loud it is and where the payoff lands. It is never a promise
of views, and the wording in the result says so.
"""
import re

SCORING_VERSION = "judge-1"
WEIGHTS = {"hook": 0.40, "engagement": 0.25, "viral": 0.20, "trend": 0.15}
LABELS = {"hook": "Hook strength", "engagement": "Engagement", "viral": "Viral potential", "trend": "Trend fit"}
CAPTION_STYLES = ("bold", "gaming", "minimal", "emphasis")
DISCLAIMER = "An estimate from the transcript, audio and timing. It is not a prediction of views."

_REACT = re.compile(r"\b(bro|no way|what the|oh my god|omg|let'?s go|wtf|insane|crazy|holy|yo+|dude|nah)\b", re.I)
_LAUGH = re.compile(r"\b(haha+|lmao+|lol|hahaha+|dying|crying)\b", re.I)
_GAME = re.compile(r"\b(kill|clutch|win|won|lost|round|game|boss|level|ranked|spawn|ult|headshot|gg|chat|stream|"
                   r"donat\w*|sub\w*|raid)\b", re.I)
_CONFLICT = re.compile(r"\b(fight|argu\w*|beef|scam|lied|cheat\w*|banned|exposed|drama|fired|caught)\b", re.I)
_MONEY = re.compile(r"(\$\s?\d|\b\d+\s?(k|grand|thousand|million|dollars?|bucks)\b)", re.I)
_YOU = re.compile(r"\b(you|your|you're|y'all)\b", re.I)
_SWEAR = re.compile(r"\b(f+u+c+k\w*|sh+i+t+\w*|damn|bitch\w*|ass|hell|wtf|stfu|mf|mother ?f\w*)\b", re.I)
_STORY = re.compile(r"\b(so (one day|then|basically)|this one time|i remember|story|told me|she said|he said|"
                    r"they said|turns out|found out|apparently|the thing is|i swear|you know what happened)\b", re.I)
_STOPW = set("""a an the and or but so to of in on at for with from by is are was were be been am i me my you your he she
it we they them his her its our their this that what who when where why how not no yes do did have has had just like
really gonna got get go going okay ok yeah yo uh um oh bro man dude nah what's that's it's i'm you're don't can't""".split())
_WEAK_START = re.compile(r"^(and|but|so|because|or|then|um+|uh+|like|yeah|okay|ok)\b", re.I)
_HOUSEKEEPING = re.compile(r"\b(subscribe|follow|link in|sponsor|discount code|be right back|brb|bathroom|"
                           r"technical difficulties|can you hear me)\b", re.I)

AUDIENCES = [
    (_GAME, "Gaming and stream fans"),
    (_LAUGH, "People who share funny moments"),
    (_CONFLICT, "Drama and commentary viewers"),
    (_MONEY, "Viewers who like high stakes and money moments"),
    (_REACT, "Gen Z short-form viewers who like big reactions"),
]


def _c(v):
    return int(max(0, min(100, round(float(v)))))


def _sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return [p.strip() for p in parts if p.strip()]


def _sentence_times(words, start):
    """[(sentence, t)] from word timings, if the moment has them."""
    out, cur, t0 = [], [], None
    for w in words or []:
        tok = str(w.get("w", "")).strip()
        if not tok:
            continue
        if not cur:
            t0 = float(w.get("s", start))
        cur.append(tok)
        if re.search(r"[.!?]$", tok):
            out.append((" ".join(cur), t0))
            cur = []
    if cur:
        out.append((" ".join(cur), t0))
    return out


def _hook_power(s):
    s_l = s.lower()
    n = len(s.split())
    p = 0
    if s.endswith("?"):
        p += 14
    if s.endswith("!"):
        p += 8
    p += 12 * len(_REACT.findall(s_l))
    p += 10 * len(_MONEY.findall(s_l)) + 10 * len(_CONFLICT.findall(s_l)) + 6 * len(_LAUGH.findall(s_l))
    if _YOU.search(s_l):
        p += 5
    if 3 <= n <= 14:
        p += 10
    elif n > 24:
        p -= 12
    if _WEAK_START.match(s_l):
        p -= 15
    if _HOUSEKEEPING.search(s_l):
        p -= 25
    return p


def detect_hook(cand, late_ok=False):
    """The strongest line in the moment and whether it comes early enough to hook, plus whether the payoff lands.
    late_ok: a payoff right at the end is the point (stories, final outcomes), not a weakness."""
    start, end = float(cand.get("start", 0)), float(cand.get("end", 0))
    dur = max(end - start, 1.0)
    timed = _sentence_times(cand.get("words"), start)
    if not timed:
        sents = _sentences(cand.get("text"))
        step = dur / max(len(sents), 1)
        timed = [(s, start + i * step) for i, s in enumerate(sents)]
    if not timed:
        return None
    best = max(timed, key=lambda st: (_hook_power(st[0]) - 2.5 * max(0.0, st[1] - start - 3.0), -st[1]))
    sent, t = best
    at = round(max(0.0, t - start), 1)
    why = []
    s_l = sent.lower()
    if sent.endswith("?"):
        why.append("asks a question the viewer wants answered")
    if _REACT.search(s_l):
        why.append("a big reaction")
    if _MONEY.search(s_l):
        why.append("money or numbers on the line")
    if _CONFLICT.search(s_l):
        why.append("conflict")
    if _LAUGH.search(s_l):
        why.append("laughter")
    if not why:
        why.append("the clearest, punchiest line in the moment")
    peak = cand.get("peak_t")
    ppos = ((float(peak) - start) / dur) if peak is not None else None
    delivers = ppos is not None and 0.2 <= ppos <= (1.01 if late_ok else 0.92)
    if ppos is None:
        payoff = "No clear peak in the audio, so the payoff is hard to judge."
    elif delivers and late_ok and ppos > 0.92:
        payoff = f"The payoff lands at the end ({round(float(peak) - start)} s), which suits this kind of clip."
    elif delivers:
        payoff = f"The payoff lands at {round(float(peak) - start)} s, with time to react after."
    elif ppos < 0.2:
        payoff = "The big moment comes almost at once, so the rest has to hold attention."
    else:
        payoff = "The payoff comes right at the end, so it may feel cut short."
    return {"t": at, "sentence": sent[:220], "why": "Strongest hook: " + ", ".join(why) + ".",
            "early": at <= 3.0, "payoff": payoff, "delivers": bool(delivers)}


def _subs4(cand):
    """Map whichever sub-scores the moment has (classic 4 or stream-first 8) onto hook/engagement/viral/trend."""
    s = cand.get("subs") or {}
    g = lambda k, d=50: float(s.get(k, d) if s.get(k) is not None else d)
    if "entertainment" in s:          # stream-first agents
        engagement = (g("entertainment") + g("retention") + g("engagement")) / 3
        viral = 0.45 * g("payoff") + 0.30 * g("shortform") + 0.25 * g("entertainment")
        trend = g("trend", (g("engagement") + g("shortform")) / 2)
        return g("hook"), engagement, viral, trend
    engagement = 0.45 * g("flow") + 0.55 * g("value")
    return g("hook"), engagement, None, g("trend")


def _viral_from_text(cand, base):
    t = (cand.get("text") or "").lower()
    v = base if base is not None else 30.0
    if base is None:
        v += min(len(_REACT.findall(t)), 6) * 4
        v += min(len(_LAUGH.findall(t)), 3) * 6
        v += min(len(_CONFLICT.findall(t)), 3) * 6
        v += min(len(_MONEY.findall(t)), 2) * 5
        quotes = [s for s in _sentences(cand.get("text")) if 2 <= len(s.split()) <= 9 and ("!" in s or _REACT.search(s))]
        v += min(len(quotes), 3) * 4
        if len(_YOU.findall(t)) >= 2:
            v += 4
    return v


def substance(text):
    """How much is actually happening in what is said, apart from the volume: (loud_only, why).
    Shouting, swearing and "bro what" reactions alone are not a moment. A joke, a story, an argument, a reveal or
    a quotable line is."""
    t = (text or "").lower()
    words = re.findall(r"[a-z0-9$']+", t)
    n = max(len(words), 1)
    noise = len(_REACT.findall(t)) + len(_SWEAR.findall(t)) + len(_LAUGH.findall(t))
    content = {w for w in words if w not in _STOPW and len(w) > 2 and not _REACT.fullmatch(w) and not _SWEAR.fullmatch(w)}
    has_thread = bool(_STORY.search(t) or _CONFLICT.search(t) or _MONEY.search(t) or "?" in (text or ""))
    loud_only = (noise / n > 0.12 and len(content) < 22 and not has_thread) or (len(content) < 10 and n >= 25)
    return loud_only, ("mostly shouting, swearing or reactions with little actually said" if loud_only else "")


QUALITY = [("entertaining", "Genuinely entertaining"), ("opening", "Opening grabs attention"),
           ("context", "Easy to follow without the stream"), ("pacing", "Keeps moving"),
           ("payoff", "Satisfying payoff"), ("shareable", "Someone would send it to a friend")]
CORE = ("entertaining", "context", "payoff")


def quality(cats, hook, cand, loud_only, flags, late_ok=False):
    """The clip-quality standard, from what is known before the clip is rendered (captions, sound and picture are
    checked on the finished file by qc.py). ok None = can't tell, which never fails a clip.
    A clip passes when at most one of the core checks (entertaining, easy to follow, payoff) and at most two checks
    in all fail."""
    s = cand.get("subs") or {}
    ctx_sub = s.get("context")
    mid = any(re.search(r"mid-(thought|sentence)|starts mid|ends mid|out of context", f, re.I) for f in flags or [])
    pay = None
    if hook and cand.get("peak_t") is not None:
        pay = bool(hook["delivers"])
    checks = {
        "entertaining": (cats["viral"] >= 50 and not loud_only,
                         "Loud, but nothing much happens" if loud_only else f"Viral potential {cats['viral']}/100"),
        "opening": (bool(hook and hook["early"]) and cats["hook"] >= 55 if hook else None,
                    (f"Best line at {hook['t']:.0f} s" if hook else "No clear opening line")),
        "context": ((float(ctx_sub) >= 50 if ctx_sub is not None else True) and not mid,
                    "Starts or ends mid-thought" if mid else "Makes sense on its own"),
        "pacing": (cats["engagement"] >= 48, f"Engagement {cats['engagement']}/100"),
        "payoff": (pay, hook["payoff"] if hook else "No clear payoff"),
        "shareable": (max(cats["viral"], cats["trend"]) >= 58 and not loud_only,
                      "Quotable or surprising enough to share" if max(cats["viral"], cats["trend"]) >= 58 else
                      "Not much to share"),
    }
    items = [{"key": k, "label": label, "ok": checks[k][0], "detail": checks[k][1]} for k, label in QUALITY]
    fails = [i["key"] for i in items if i["ok"] is False]
    ok = sum(1 for k in fails if k in CORE) <= 1 and len(fails) <= 2
    return {"checks": items, "passed": sum(1 for i in items if i["ok"]), "of": len(items), "pass": ok,
            "fails": fails}


def best_layout(cand, layout=None):
    if layout in ("crop", "blur", "split"):
        return {"crop": "face", "blur": "screen", "split": "split"}[layout]
    t = (cand.get("text") or "").lower()
    if len(_GAME.findall(t)) >= 2:
        return "split"
    return "face"


def caption_style(cand):
    t = (cand.get("text") or "").lower()
    if len(_GAME.findall(t)) >= 2:
        return "gaming"
    if len(_REACT.findall(t)) + len(_LAUGH.findall(t)) >= 3:
        return "emphasis"
    wps = len(t.split()) / max(float(cand.get("end", 0)) - float(cand.get("start", 0)), 1.0)
    if wps > 3.6:
        return "minimal"          # fast talkers: keep the screen clean
    return "bold"


def recommended_duration(cand, hook, lo=20, hi=60, best=None):
    dur = float(cand.get("end", 0)) - float(cand.get("start", 0))
    peak = cand.get("peak_t")
    if peak is not None:
        ideal = (float(peak) - float(cand["start"])) + 4.0
        if hook and hook["t"] > 2:
            ideal -= hook["t"] - 1
    else:
        ideal = dur
    if best and best[0] <= hi and best[1] >= lo:          # the clip profile's best length, inside your limits
        ideal = max(max(lo, best[0]), min(min(hi, best[1]), ideal))
    ideal = max(lo, min(hi, ideal))
    return int(round(ideal))


def _profile_weights(prof, trained):
    """The clip profile's weights, nudged halfway towards the weights learned from your own results (if any)."""
    if not prof.judge:
        return trained
    if not trained:
        return dict(prof.judge)
    w = {k: 0.5 * prof.judge[k] + 0.5 * float(trained.get(k, WEIGHTS[k])) for k in WEIGHTS}
    s = sum(w.values()) or 1.0
    return {k: round(v / s, 4) for k, v in w.items()}


def evaluate(cand, layout=None, lo=20, hi=60, weights=None, version=None, profile=None, campaign=None, creator_id=None):
    """The Viral Judge verdict for one moment. Adds cand['judge'] and returns it.
    profile: the clip profile key (Viral Moments if None). campaign / creator_id: used by Content Rewards Optimiser."""
    import clip_profiles
    prof = clip_profiles.get(profile)
    std = prof.key == clip_profiles.DEFAULT
    hook_s, eng, viral_base, trend = _subs4(cand)
    viral = _viral_from_text(cand, viral_base)
    p_labels = []
    if not std:
        pv, p_labels = clip_profiles.profile_viral(cand.get("text"), prof.key)
        viral += pv
        if prof.uses == "trends":
            trend += 4 * min(len(_humour(cand.get("text") or "")), 3)
    hook = detect_hook(cand, late_ok=prof.late_payoff)
    if hook:
        if hook["early"]:
            hook_s += 6
        elif hook["t"] > 6:
            hook_s -= 8
        if hook["delivers"]:
            viral += 6
    loud_only, loud_why = substance(cand.get("text"))
    if loud_only:            # volume isn't a moment: don't let shouting alone carry a clip
        viral -= 12
    cats = {"hook": _c(hook_s), "engagement": _c(eng), "viral": _c(viral), "trend": _c(trend)}
    w = (weights or WEIGHTS) if std else (_profile_weights(prof, weights) or WEIGHTS)
    total = _c(sum(cats[k] * w[k] for k in WEIGHTS))
    flags = [f for f in (cand.get("flags") or [])]
    fit = None
    if prof.uses == "campaign" and campaign:
        fit = clip_profiles.campaign_fit(cand, campaign, creator_id)
        total = _c((1 - clip_profiles.CAMPAIGN_SHARE) * total + clip_profiles.CAMPAIGN_SHARE * fit["score"])
        if fit["broke"]:
            flags.insert(0, "May break a campaign restriction")
        if not fit["eligible"]:
            flags.insert(0, "Not eligible for the campaign: " + next(i["detail"] for i in fit["items"] if i["label"].startswith("Creator")))
    text = cand.get("text") or ""
    if _HOUSEKEEPING.search(text.lower()):
        flags.append("Mentions housekeeping (subscribe, sponsor, be right back)")
    dur = float(cand.get("end", 0)) - float(cand.get("start", 0))
    if dur < lo - 0.5:
        flags.append(f"Shorter than your {lo} s minimum")
    if dur > hi + 0.5:
        flags.append(f"Longer than your {hi} s maximum")
    if hook and not hook["early"]:
        flags.append(f"Best hook only arrives at {hook['t']:.0f} s")
    if hook and not hook["delivers"] and cand.get("peak_t") is not None:
        flags.append(hook["payoff"])
    if loud_only:
        flags.insert(0, "Loud, but nothing much happens: " + loud_why)
    qual = quality(cats, hook, cand, loud_only, flags, prof.late_payoff)
    for i in qual["checks"]:
        if i["ok"] is False and i["key"] in ("entertaining", "payoff", "context") and not loud_only:
            flags.append(f"Quality: {i['label'].lower()}? {i['detail']}")
    weaknesses = list(dict.fromkeys(flags))[:5]
    severe = any(re.search(r"avoid|housekeeping|mid-thought|nothing much|restriction|not eligible|mean or angry", f, re.I)
                 for f in weaknesses)
    if total >= 75 and cats["hook"] >= 65 and not severe and qual["pass"]:
        rec = "publish"
    elif total < 50 or not qual["pass"]:
        rec = "reject"
    else:
        rec = "review"
    explain = {
        "hook": _explain_hook(cats["hook"], hook),
        "engagement": _band(cats["engagement"], "Keeps moving with reactions and a clear story",
                            "Some slower stretches between the good bits", "Slow, with long gaps or little happening"),
        "viral": _band(cats["viral"], "Quotable, shareable lines and a clear payoff",
                       "Has a moment people could share, but it is not the strongest", "Few lines people would repeat or send to a friend"),
        "trend": _band(cats["trend"], "Fits current slang, topics or streamer culture",
                       "Some fit with what is popular now", "Little link to what is trending right now"),
    }
    aud = [label for rx, label in AUDIENCES if rx.search(text)][:3] or ["General short-form viewers"]
    if not std:
        aud = list(dict.fromkeys([prof.audience] + [a for a in aud if a != "General short-form viewers"]))[:3]
        explain["profile"] = (f"Judged as {prof.name}: " + (("it has " + ", ".join(p_labels[:3]).lower() + ".") if p_labels else
                              "none of what this profile looks for came up, so it scores on the basics."))
        if prof.uses == "campaign":
            explain["profile"] = (f"Judged as {prof.name}: {fit['score']}/100 fit with the campaign, which is "
                                  f"{round(clip_profiles.CAMPAIGN_SHARE * 100)}% of the score.") if fit else \
                f"Judged as {prof.name}, but no campaign is attached, so it was scored like Viral Moments."
    out = {
        "version": version or SCORING_VERSION, "weights": w, "humour": _humour(text), "scores": cats, "total": total, "explain": explain, "hook": hook,
        "duration": recommended_duration(cand, hook, lo, hi, None if std else prof.length), "layout": best_layout(cand, layout),
        "caption_style": (prof.caption if not std and prof.caption else caption_style(cand)), "audience": aud, "weaknesses": weaknesses,
        "recommendation": rec, "note": DISCLAIMER, "quality": qual,
        "peak_t": cand.get("peak_t"), "finder_score": cand.get("total"), "span": [round(float(cand.get("start", 0)), 2), round(float(cand.get("end", 0)), 2)],
        "profile": {"key": prof.key, "name": prof.name, "color": prof.color, "icon": prof.icon, "looks_for": p_labels[:4]},
    }
    if fit:
        out["campaign_fit"] = fit
    cand["judge"] = out
    return out


def _humour(text):
    try:
        import intel
        return intel.humour(text)[:3]
    except Exception:
        return []


def _band(v, hi, mid, lo):
    return hi if v >= 70 else mid if v >= 50 else lo


def _explain_hook(v, hook):
    if not hook:
        return "No clear opening line found."
    if v >= 70:
        return "Grabs attention in the first seconds: " + hook["why"][len("Strongest hook: "):]
    if hook["early"]:
        return "Opens reasonably, but the first line could hit harder."
    return f"The best line comes at {hook['t']:.0f} s. Trimming the start would make it hit sooner."


def evaluate_all(cand, layout=None, lo=20, hi=60, weights=None, version=None, primary=None, campaign=None, creator_id=None):
    """The Viral Judge under every clip profile. The verdict shown is the picked profile's (`primary`), or the profile
    the clip fits best when none was picked. Every profile's score is kept in the verdict's 'fits'."""
    import clip_profiles
    subs_by = cand.get("_subs_by") or {}
    res = {}
    for p in clip_profiles.in_play(campaign):
        c = dict(cand, subs=subs_by.get(p.key, cand.get("subs")))
        c.pop("judge", None)
        res[p.key] = evaluate(c, layout, lo, hi, weights, version, profile=p.key, campaign=campaign, creator_id=creator_id)
    best = max(res, key=lambda k: (res[k]["total"], -clip_profiles.get(k).number))
    use = primary if primary in res else best
    out = dict(res[use])
    out["fits"] = sorted(({"key": k, "name": clip_profiles.get(k).name, "number": clip_profiles.get(k).number,
                           "color": clip_profiles.get(k).color, "icon": clip_profiles.get(k).icon, "score": j["total"],
                           "recommendation": j["recommendation"]} for k, j in res.items()),
                         key=lambda f: (-f["score"], f["number"]))
    out["best_fit"] = best
    out["picked"] = use if primary in res else None
    cand["judge"] = out
    return out
