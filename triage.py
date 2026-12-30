"""The AI finishes the Review Queue by itself: every clip is posted or deleted, nothing piles up undecided.

autopost.py posts the clips that pass its check. This looks after the ones that don't:
  * The clip is good but its text isn't (untrue, vague, or the AI isn't sure enough): the video is kept, always (Lachie,
    2026-12-22: "changing the caption and keeping the video and posting it"). The AI is told what was wrong and writes
    new hooks, TRIES rounds at once and up to ALL_TRIES in total, hours apart, with Claude once it can be asked again. A
    new hook is checked against the transcript and what is on screen BEFORE the clip is rendered again, so a render is
    only spent on a hook that passed. The finished clip then goes through autopost's full check like any other.
  * Still none that the check is sure about: the most engaging one that isn't made up is used (SETTLE). A clip never goes up
    with a plain title like "Kai on stream" (Lachie: "not okay at all"); without a single usable hook, the AI keeps
    writing new ones.
  * Gambling (gambling.py) and anything else against the community guidelines (guidelines.py) is never posted, so those
    clips are deleted too.
  * Rated under 78 from a campaign, or under 85 without one (queuerules.floor): always deleted (Lachie, 2026-12-28).
  * The clip itself isn't good enough (rated under your automatic-posting score, too short, breaks a campaign's rule) or it
    has sat a week without passing (three weeks for a one-video campaign): it is deleted straight away (Lachie, 2026-12-22: "delete if not good enough"). Only
    its title, score, transcript and the reason stay, in the Library. That isn't a rejection by you, so ClipForge doesn't
    learn from it. The one other case: wrong text is burned into the video and the recording is gone, so it can't be
    changed. The recording is kept until a clip is posted or deleted, so that should be rare.

Left alone: clips you edited, trimmed, scheduled or made yourself (clips.mine), and everything over those ratings while
automatic posting or the AI isn't set up, because then nothing could be posted and the queue is yours.
Switch: "queue_auto" (Publishing page), on by default when automatic posting is on.
"""
import json
import threading
import time
import traceback
from pathlib import Path

import autopost
import db

TRIES = 2            # rounds of new hooks in one go (each round is several hooks)
ALL_TRIES = 4        # rounds in total; after that the best hook so far is used, or one more round is written every AGAIN
AGAIN = 8 * 3600
SETTLE = 50          # that best hook: at least this sure it's true and engaging (under 50 the judge calls it wrong)
LATER = 3 * 3600     # the wait between two goes
CLAUDE_WAIT = 86400  # a clip younger than this waits for Claude when Claude writes your hooks but has stopped for now
RENDER_TRIES = 3     # failed renders (LATER apart) before the recording counts as gone
OPTIONS = 3          # hooks checked per round
GONE = "Its hook needed changing, but the stream's video is no longer available to make it again."
_fixing = set()      # clips whose new hook is being rendered right now


def on(cfg):
    return autopost.on(cfg) and cfg.get("queue_auto") != "0"


def _ai_ready(st):
    import localai
    return all(localai.pick(st, "writer")) and all(localai.pick(st, "vision"))


def _yours(c):
    return bool(c.get("mine")) or "Added by you" in (c.get("reasons") or "")


def waiting(user_id):
    """Clips in the Review Queue that nobody has decided on and that are the AI's to finish."""
    import queuerules
    rows = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.status='ready' "
                "AND c.decision IS NULL AND c.auto_posted IS NULL AND c.score IS NOT NULL AND c.file IS NOT NULL AND COALESCE(c.uncensored,0) NOT IN (1,3) "
                f"AND c.cleared IS NULL AND {queuerules.WAITING} AND (c.qc IS NULL OR json_extract(c.qc,'$.ok') IS NOT 0) "
                "AND NOT EXISTS (SELECT 1 FROM scheduled_posts s WHERE s.clip_id=c.id AND s.status='waiting') "
                "AND NOT EXISTS (SELECT 1 FROM publishes b WHERE b.clip_id=c.id AND b.status IN "
                "('queued','uploading','processing','retrying')) "
                "ORDER BY c.score DESC, c.id", (user_id,))
    hidden = queuerules.held_back(user_id)
    return [c for c in rows if c["id"] not in hidden and c["id"] not in _fixing and not _yours(c)]


def score_bar(pid, cfg):
    """The lowest score that stays in the queue, for a clip of this project (lower for a running campaign)."""
    import queuerules
    return int(autopost.score_bar(cfg, queuerules.in_campaign(pid)))


def goes_anyway(pid, score, st, user_id):
    """Will a clip with this score be deleted however good its hook is? Then no Claude request is spent on it."""
    import queuerules
    cfg = autopost.settings(st=st)
    if score is not None and score < queuerules.floor(pid):
        return True
    return score is not None and score < score_bar(pid, cfg) and on(cfg) and _ai_ready(st) \
        and bool(db.get_connection(user_id, "youtube"))


def _clip_is_the_problem(k):
    """A failed check that a new hook can't put right."""
    return next((p for p in k.get("problems") or [] if p.startswith(("misses the quality standard", "shorter than"))), None)


def verdict(c, cfg, now=None):
    """What should happen to a waiting clip: (action, reason). action: 'remove', 'fix' (new hook), 'later' (new hook, but
    not yet) or 'wait' (it is about to be checked or posted by autopost.py)."""
    import guidelines
    now = now or time.time()
    bad = guidelines.reason(c)
    if bad:
        return "remove", bad
    bar = score_bar(c["project_id"], cfg)
    if c["score"] < bar:
        return "remove", f"Rated {c['score']}. Clips need {bar} or more to post by themselves."
    old = now - (c.get("created") or now) > autopost.fresh_for(c, cfg)
    if old and not autopost.passed(c, cfg):
        return "remove", "It waited too long without being posted."
    if c.get("uncensored"):           # the recording is gone, so the words on the video can't be starred out any more
        return ("remove", "It has a curse word or slur in it that can't be taken out any more.") \
            if old else ("wait", "")
    # (one that passed but never went up, say because YouTube was signed out, is good enough: it stays for you)
    if autopost._len(c) < autopost.MIN_LEN - 0.5:
        return "remove", f"Shorter than {autopost.MIN_LEN} seconds."
    import rules
    broken = [b for b in rules.broken_rules(c) if b != "Campaign has started"]
    if broken:
        return "remove", "It breaks a campaign rule: " + ", ".join(broken) + "."
    k = autopost.check_of(c)
    if not k or k.get("retry") or autopost.passed(c, cfg):
        return "wait", ""
    if _clip_is_the_problem(k):
        return "remove", _sentence(_clip_is_the_problem(k))
    if not can_render(c):
        return "remove", GONE + " " + _sentence((k.get("problems") or [""])[0])
    return ("later" if (c.get("hook_next") or 0) > now else "fix"), ""


def can_render(c):
    """Can this clip's video be made again? Not when it was caught live and the recording has been deleted since."""
    import footage
    if not json.loads(c.get("cards") or "[]"):
        return True                   # the hook isn't on the video, so nothing has to be rendered
    p = db.get_project(c["project_id"]) or {}
    src = p.get("source") or ""
    return not p.get("live_session") or bool(p.get("src_path")) or Path(src).exists() \
        or footage.have(p["id"], c["t0"] - 1.0, c["t1"] + 1.0)


def _sentence(s):
    s = (s or "").strip()
    return s[:1].upper() + s[1:] + ("" if s.endswith(".") or not s else ".")


def let_go(cid, why, now=None):
    """Take a clip out of the queue and delete its video, unless you decided on it, edited it or it was posted in the meantime."""
    db.x("UPDATE clips SET let_go=?, let_go_why=? WHERE id=? AND let_go IS NULL AND decision IS NULL AND auto_posted IS NULL "
         "AND COALESCE(mine,0)=0", (now or time.time(), why[:300], cid))
    c = db.get_clip(cid)
    if c and c.get("let_go") and not c.get("cleared"):
        import storage
        storage._clear_clip(c, "let_go")


def sweep(now=None):
    """Called every minute, just after autopost.sweep. Takes out what can't be posted, and starts at most one new hook,
    in the background, never at the same time as a caption check (they share the AI)."""
    with autopost._turn:
        _sweep(now)


def _sweep(now=None):
    import instant
    import queuerules
    now = now or time.time()
    for u in db.q("SELECT id FROM users"):
        st = db.get_settings(u["id"])
        cfg = autopost.settings(st=st)
        if st.get("clear_before"):
            clear_old(u["id"], st["clear_before"], now)
        clear_low(u["id"], now)
        if not on(cfg) or not db.get_connection(u["id"], "youtube") or not _ai_ready(st):
            continue
        if not st.get("text_deletes_back"):
            bring_back(u["id"], st, cfg)
        todo, unchecked = [], False
        can_post = {c["id"] for c in autopost.candidates(u["id"], cfg, now)}
        for c in waiting(u["id"]):
            act, why = verdict(c, cfg, now)
            if act == "remove":
                let_go(c["id"], why, now)
            elif act == "fix":
                todo.append(c)
            elif c["id"] in can_post and autopost.check_of(c) is None:
                unchecked = True
        videos = queuerules.video_projects(u["id"], cfg)
        todo = instant.first(autopost.in_order(todo, videos, queuerules.campaign_projects(u["id"])), cfg, now)
        # first checks come first: they may pass as they are (but not before a standout moment that was live just now)
        if todo and (not unchecked or instant.hot(todo[0], cfg, now)) and not _fixing and not autopost._running.is_set():
            autopost._running.set()
            threading.Thread(target=_fix_bg, args=(todo[0]["id"], st), daemon=True, name="hook-fix").start()
            return


def _fix_bg(cid, st):
    import claudeplan
    import instant
    try:
        claudeplan.urgent(instant.is_hot(cid))
        c = db.get_clip(cid)
        if c:
            fix(c, st)
    except Exception:
        traceback.print_exc()
    finally:
        autopost._running.clear()
        instant.soon(cid)


# ---------------------------------------------------------------- a new hook

def _note(c, seen):
    """What the hook writer is told about the hooks that failed."""
    k = autopost.check_of(c) or {}
    cap = json.loads(c.get("cap") or "null") or {}
    why = next((s["why"] for s in k.get("scores") or [] if s.get("why")), "") or "; ".join(k.get("problems") or [])
    lines = [f"\"{cap.get('main') or cap.get('title') or ''}\" ({why[:240]})"] + [f"\"{h}\" ({w[:160]})" for h, w in seen[-3:]]
    return ("These hooks for this clip were turned down by a fact check: " + "; ".join(lines) + ". Write 10 different ones. "
            "Each must be about the specific thing that really happens in the clip, said or seen. Exaggerating the reaction "
            "is fine, inventing an event isn't. Don't write \"said that\" without saying about what, and don't guess who did it.")


def _better(c, st, ask, write, seen, judge=None, spare=None, look=None):
    """One round of new hooks. -> the clip's new caption with a hook the AI judge accepts, or None. Every hook that
    failed is added to `seen` with the reason. judge: Claude, reading them all in one request (autopost.claude_judge). spare: hooks that
    weren't sure enough but aren't made up either are added here. look: the clip's stills (seeing.Look)."""
    import rules
    k = autopost.check_of(c) or {}
    proj = db.get_project(c["project_id"]) or {}
    ctx = rules.context_for_project(proj) if proj else {}
    camp = (ctx or {}).get("campaign")
    tags = rules._hashtags(camp.get("hashtags")) if camp else []
    names, who = autopost.names_for(c, proj), autopost.who_for(c, proj)
    cfg = autopost.settings(st=st)
    bar = autopost.confidence_bar(cfg, autopost._video(c, cfg))
    old = json.loads(c.get("cap") or "null") or {}
    cap = write(c, _note(c, seen), ctx)
    if cap.get("writer") != "ai":
        raise RuntimeError("the hook writer didn't answer")
    if old.get("attribution") and not cap.get("attribution"):
        cap["attribution"] = old["attribution"]
    if old.get("hooks"):
        cap["hooks"] = old["hooks"]
    import captions
    fits = []
    for o in (cap.get("options") or [{"text": cap.get("main")}])[:OPTIONS]:
        new = {**cap, "main": o["text"], "title": captions._title_case(o["text"])}
        if new["title"] == old.get("title"):
            continue
        bad = autopost.rule_problems(c, new, tags, names)
        if bad:
            seen.append((o["text"], bad[0]))
            continue
        fits.append(new)
    text, screen = c.get("transcript") or "", k.get("screen") or "not known"
    read = judge(text, screen, [(n["title"], n["main"]) for n in fits], who,
                 look.jpgs() if look else None) if judge and fits else None
    for i, new in enumerate(fits):
        s = read[i] if read else autopost.score_hook(ask, text, screen, new["title"], new["main"], who, 0.1)
        if s["misleading"] or min(s[x] for x in autopost.SCORE_KEYS) < bar:
            seen.append((new["main"], s["why"]))
            if spare is not None and _usable([s]):
                spare.append({**new, "sure": _sure([s])})
            continue
        return {**new, "sure": _sure([s])}
    return None


def _sure(scores):
    return min(s[k] for s in scores for k in autopost.SCORE_KEYS)


def _usable(scores):
    """Good enough for when nothing better was written: not made up, and more right than wrong on every point."""
    return bool(scores) and not any(s.get("misleading") for s in scores) and _sure(scores) >= SETTLE


def _spares(c):
    """The usable hooks written for this clip so far: the ones kept from earlier rounds, and the one it has now."""
    out = json.loads(c.get("hook_spare") or "[]")
    k, cap = autopost.check_of(c) or {}, json.loads(c.get("cap") or "null") or {}
    if cap.get("writer") == "ai" and _usable(k.get("scores")) and not autopost.blockers(k) \
            and not any(o["title"] == cap.get("title") for o in out):
        out.append({**cap, "sure": _sure(k["scores"])})
    return out


def _write(st, look):
    import localai
    import pipeline
    host, model = localai.pick(st, "writer")
    return lambda c, note, ctx: pipeline.clip_hook_and_caption(
        c.get("transcript") or "", c.get("title") or "", host, model, pipeline._json(c.get("judge")), None, "", ctx, note=note,
        look=look)


def _claude_later(c, now):
    """Claude writes your hooks but can't be asked right now (its share or your plan's limit is used up): worth waiting for."""
    import claudeplan
    import pipeline
    return pipeline.claude_key_for({"user_id": autopost._owner(c)}) == claudeplan.PLAN and not claudeplan.usable() \
        and now - (c.get("created") or 0) < CLAUDE_WAIT


def fix(c, st, ask=None, write=None):
    """New hooks for a clip whose hook failed the check. A hook that passes goes on the clip, which is rendered again if
    the hook is burned in. If none does, the clip is tried again later, and in the end the best of them is used."""
    import localai
    import pipeline
    import seeing
    if (c.get("hook_tries") or 0) >= TRIES and _claude_later(c, time.time()):
        db.update("clips", c["id"], hook_next=time.time() + 3600)
        return False
    judge = autopost.claude_judge(c) if ask is None else None
    ask = ask or autopost.asker(*localai.pick(st, "writer"))
    look = seeing.clip(c, st)
    write = write or _write(st, look)
    seen, new, tries, spare = [], None, c.get("hook_tries") or 0, _spares(c)
    most = TRIES if tries < TRIES else max(ALL_TRIES, tries + 1)
    while new is None and tries < most:
        try:
            new = _better(c, st, ask, write, seen, judge, spare, look)
        except (TimeoutError, OSError, RuntimeError):
            # the AI is busy, stopped or wrote nothing usable. That says nothing about the clip, and deleting can't be
            # undone, so this round doesn't count: the clip is looked at again in 6 hours (autopost.RECHECK)
            traceback.print_exc()
            k = {**(autopost.check_of(c) or {}), "retry": True, "checked": time.time()}
            db.update("clips", c["id"], autocheck=json.dumps(k), hook_tries=tries)
            return False
        tries += 1
        db.update("clips", c["id"], hook_tries=tries, hook_spare=json.dumps(spare))
    now = db.get_clip(c["id"])
    if not now or now.get("mine") or now.get("decision") or now.get("cap") != c.get("cap") or now["status"] != "ready":
        return False                  # you got to it first
    if tries >= ALL_TRIES and (new or spare):
        # the last one stays: turned down once more after its render, it went round again for ever (clip 582: 56 renders)
        new = autopost.settle(new or max(spare, key=lambda o: o["sure"]))
    if new is None:
        db.update("clips", c["id"], hook_next=time.time() + (LATER if tries < ALL_TRIES else AGAIN))
        return False
    old = json.loads(c.get("cap") or "null") or {}
    if new["title"] == old.get("title"):          # the hook it already has turned out to be the best one
        db.update("clips", c["id"], cap=json.dumps(new))
        return True
    upd = {"cap": json.dumps(new), "title": new["title"]}
    cards = pipeline._json(c.get("cards"), []) or []
    if old.get("writer") == "plain" and not cards:       # 2026122221 could take the hook off: this one goes back on
        cards = [{"start": 0.3, "end": 4.0}]
    if not cards:                     # no hook burned onto the video: nothing to render
        db.update("clips", c["id"], **upd)
        return True
    cards = [{**cards[0], "text": new["title"]}] + cards[1:]
    _fixing.add(c["id"])
    pipeline.snapshot_current(c["id"])
    db.update("clips", c["id"], cards=json.dumps(cards), status="queued", **upd)
    import instant
    pipeline.submit(_render, c, prio=0 if instant.is_hot(c["id"]) else 3)
    return True


def _render(before):
    """Render the clip with its new hook. If that fails, the old video still has the old hook on it, so its old caption
    goes back too. It is tried again later (the site may only be down); after RENDER_TRIES the recording is gone for good
    and the clip leaves the queue."""
    import pipeline
    cid = before["id"]
    try:
        pipeline._length_fixed.add(cid)       # a failed render goes back to the video it had
        pipeline.render_clip_row(cid)
        c = db.get_clip(cid)
        if c and (c.get("version") or 0) <= (before.get("version") or 0):
            db.update("clips", cid, cap=before["cap"], cards=before["cards"], title=before["title"], status="ready",
                      file=before["file"], error=None, hook_next=time.time() + LATER,
                      render_fails=(c.get("render_fails") or 0) + 1)
            if (c.get("render_fails") or 0) + 1 >= RENDER_TRIES:
                let_go(cid, GONE)
        elif c:
            db.update("clips", cid, render_fails=0,
                      hook_next=time.time() + AGAIN if (c.get("hook_tries") or 0) >= ALL_TRIES else None)
    finally:
        pipeline._length_fixed.discard(cid)
        _fixing.discard(cid)
        import instant
        instant.soon(cid)


# ---------------------------------------------------------------- clips deleted for their text, before that stopped

def bring_back(user_id, st, cfg):
    """Once: good clips that were deleted only because of their text are made again from the recording, and then get a new
    hook like any other. The ones caught live can't be: their recording is gone. -> the clip ids"""
    import pipeline
    db.set_setting(user_id, "text_deletes_back", "1")
    out = []
    for c in db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.let_go IS NOT NULL "
                  "AND c.file IS NULL AND c.decision IS NULL AND c.auto_posted IS NULL AND c.created>? AND "
                  "(c.let_go_why LIKE 'The AI couldn''t write a hook%' OR c.let_go_why LIKE 'Its hook needed changing%')",
                  (user_id, time.time() - autopost.FRESH + 86400)):
        if c["score"] is None or c["score"] < score_bar(c["project_id"], cfg) or not can_render(c):
            continue
        db.update("clips", c["id"], let_go=None, let_go_why=None, status="queued", hook_tries=0, hook_next=None, hook_spare=None,
                  autocheck=None, error=None)
        pipeline.submit(_remake, c, prio=4)
        out.append(c["id"])
    return out


def _remake(before):
    import pipeline
    pipeline.render_clip_row(before["id"])
    c = db.get_clip(before["id"])
    if c and not c.get("file"):          # its recording is gone after all: as it was
        db.update("clips", c["id"], status="ready", error=None, let_go=before["let_go"], let_go_why=GONE)


# ---------------------------------------------------------------- clips under the lowest rating

def clear_low(user_id, now=None):
    """Delete the undecided clips rated under queuerules.floor, also the ones the queue already held back, and whether or
    not automatic posting is on. Stays: clips you approved, scheduled or worked on, and clips that are being posted or
    already are. -> the clip ids"""
    import queuerules
    rows = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.status='ready' "
                f"AND c.score<? AND c.decision IS NULL AND c.auto_posted IS NULL AND c.cleared IS NULL AND {queuerules.WAITING} "
                "AND NOT EXISTS (SELECT 1 FROM scheduled_posts s WHERE s.clip_id=c.id AND s.status='waiting') "
                "AND NOT EXISTS (SELECT 1 FROM publishes b WHERE b.clip_id=c.id AND b.status IN "
                "('queued','uploading','processing','retrying','done'))", (user_id, queuerules.GENERIC))
    low = [c for c in rows if c["score"] < queuerules.floor(c["project_id"]) and not _yours(c) and c["id"] not in _fixing]
    for c in low:
        bar = queuerules.floor(c["project_id"])
        let_go(c["id"], f"Rated {c['score']}. " + (f"Campaign clips need {bar} or more." if bar == queuerules.CAMPAIGN else
                                                    f"Clips without a campaign need {bar} or more."), now)
    return [c["id"] for c in low]


# ---------------------------------------------------------------- old clips, once (Lachie, 2026-12-23)

def clear_old(user_id, day, now=None):
    """Once: delete the undecided clips of streams and videos from before `day` (YYYY-MM-DD, Perth), so the newest go up.
    Stays: clips you approved, scheduled or worked on, clips already posted, clips of a campaign that is still running, and
    clips where nobody knows when the stream was. -> the clip ids"""
    import monitor
    import queuerules
    db.set_setting(user_id, "clear_before", "")
    limit = monitor.clip_since({"clip_since": day})
    rows = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id LEFT JOIN campaigns k ON k.id=p.campaign_id "
                "WHERE p.user_id=? AND c.status='ready' AND c.decision IS NULL AND c.auto_posted IS NULL AND c.cleared IS NULL "
                f"AND {queuerules.WAITING} AND NOT (COALESCE(k.active,0)=1 AND (COALESCE(k.end_date,'')='' OR k.end_date>=?)) "
                "AND NOT EXISTS (SELECT 1 FROM scheduled_posts s WHERE s.clip_id=c.id AND s.status='waiting') "
                "AND NOT EXISTS (SELECT 1 FROM publishes b WHERE b.clip_id=c.id AND b.status IN "
                "('queued','uploading','processing','retrying','done'))", (user_id, time.strftime("%Y-%m-%d")))
    when = autopost.stream_starts(c["project_id"] for c in rows)
    old = [c["id"] for c in rows if when.get(c["project_id"], limit) < limit and not _yours(c) and c["id"] not in _fixing]
    for cid in old:
        let_go(cid, "From an older stream. You asked for these to be deleted so the newest clips go up first.", now)
    return old


# ---------------------------------------------------------------- for the dashboard

def state(user_id, now=None):
    """What the AI is doing with the queue, and how many clips it deleted in the last 24 hours."""
    now = now or time.time()
    st = db.get_settings(user_id)
    cfg = autopost.settings(st=st)
    active = on(cfg) and bool(db.get_connection(user_id, "youtube")) and _ai_ready(st)
    n = {"posting": 0, "checking": 0, "fixing": len(_fixing)}
    if active:
        for c in waiting(user_id):
            act, _why = verdict(c, cfg, now)
            n["fixing" if act in ("fix", "later") else "posting" if autopost.passed(c, cfg) else "checking"] += act != "remove"
    r = db.q("SELECT COUNT(*) AS n FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.let_go>=?",
             (user_id, now - 86400), one=True)
    return {"on": active, **n, "deleted_today": r["n"]}
