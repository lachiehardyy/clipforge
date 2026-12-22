"""The AI finishes the Review Queue by itself: every clip is posted or taken out, nothing piles up undecided.

autopost.py posts the clips that pass its check. This looks after the ones that don't:
  * The clip is good but its hook isn't (untrue, vague, or the AI isn't sure enough): the AI is told what was wrong and
    writes new hooks, up to TRIES times. A new hook is checked against the transcript and what is on screen BEFORE the
    clip is rendered again, so a render is only spent on a hook that passed. The finished clip then goes through
    autopost's full check like any other.
  * No new hook passes, the clip is rated under your automatic-posting score, or it has sat undecided for a week: it is
    taken out of the queue with the reason. That isn't a rejection (ClipForge doesn't learn from it). It stays under
    "Taken out by the AI" for KEEP_HOURS, where you can put it back; then its video is deleted.

Left alone: clips you edited, trimmed, scheduled, made yourself or put back (clips.mine), and everything while automatic
posting or the AI isn't set up, because then nothing could be posted and the queue is yours.
Switch: "queue_auto" (Publishing page), on by default when automatic posting is on.
"""
import json
import threading
import time
import traceback
from pathlib import Path

import autopost
import db

TRIES = 2            # rounds of new hooks (each round is several hooks)
OPTIONS = 3          # hooks checked per round
KEEP_HOURS = 48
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
                "AND c.decision IS NULL AND c.auto_posted IS NULL AND c.score IS NOT NULL AND c.file IS NOT NULL "
                f"AND c.cleared IS NULL AND {queuerules.WAITING} AND (c.qc IS NULL OR json_extract(c.qc,'$.ok') IS NOT 0) "
                "AND NOT EXISTS (SELECT 1 FROM scheduled_posts s WHERE s.clip_id=c.id AND s.status='waiting') "
                "ORDER BY c.score DESC, c.id", (user_id,))
    hidden = queuerules.held_back(user_id)
    return [c for c in rows if c["id"] not in hidden and c["id"] not in _fixing and not _yours(c)]


def _clip_is_the_problem(k):
    """A failed check that a new hook can't put right."""
    return next((p for p in k.get("problems") or [] if p.startswith(("misses the quality standard", "shorter than"))), None)


def verdict(c, cfg, now=None):
    """What should happen to a waiting clip: (action, reason). action: 'remove', 'fix' (new hook) or 'wait' (it is about
    to be checked or posted by autopost.py)."""
    now = now or time.time()
    bar = int(autopost.score_bar(cfg))
    if c["score"] < bar:
        return "remove", f"Rated {c['score']}. Clips need {bar} or more to post by themselves."
    if now - (c.get("created") or now) > autopost.FRESH:
        return "remove", "It waited a week without being posted."
    if autopost._len(c) < autopost.MIN_LEN - 0.5:
        return "remove", f"Shorter than {autopost.MIN_LEN} seconds."
    k = autopost.check_of(c)
    if not k or k.get("retry") or autopost.passed(c, cfg):
        return "wait", ""
    if _clip_is_the_problem(k):
        return "remove", _sentence(_clip_is_the_problem(k))
    if (c.get("hook_tries") or 0) >= TRIES:
        return "remove", "The AI couldn't write a hook that's true to the clip. " + _sentence((k.get("problems") or [""])[0])
    if not can_render(c):
        return "remove", GONE + " " + _sentence((k.get("problems") or [""])[0])
    return "fix", ""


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
    """Take a clip out of the queue, unless you decided on it, edited it or it was posted in the meantime."""
    db.x("UPDATE clips SET let_go=?, let_go_why=? WHERE id=? AND let_go IS NULL AND decision IS NULL AND auto_posted IS NULL "
         "AND COALESCE(mine,0)=0", (now or time.time(), why[:300], cid))


def put_back(c):
    """You want this one: back in the queue, and the AI won't take it out again."""
    import pipeline
    db.update("clips", c["id"], let_go=None, let_go_why=None, mine=1)
    if c.get("cleared") and c.get("cleared_why") == "let_go":       # its video was already deleted: make it again
        db.update("clips", c["id"], cleared=None, cleared_why=None, status="queued")
        pipeline.submit(pipeline.render_clip_row, c["id"], prio=0)


def expired(now=None):
    """Taken-out clips whose video can go."""
    now = now or time.time()
    return db.q("SELECT * FROM clips WHERE let_go IS NOT NULL AND let_go<? AND file IS NOT NULL AND cleared IS NULL "
                "AND decision IS NULL AND status NOT IN ('queued','rendering')", (now - KEEP_HOURS * 3600,))


def sweep(now=None):
    """Called every minute, just before autopost.sweep. Takes out what can't be posted, and starts at most one new hook,
    in the background, never at the same time as a caption check (they share the AI)."""
    now = now or time.time()
    for u in db.q("SELECT id FROM users"):
        st = db.get_settings(u["id"])
        cfg = autopost.settings(st=st)
        if not on(cfg) or not db.get_connection(u["id"], "youtube") or not _ai_ready(st):
            continue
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
        # first checks come first: they may pass as they are
        if todo and not unchecked and not _fixing and not autopost._running.is_set():
            autopost._running.set()
            threading.Thread(target=_fix_bg, args=(todo[0]["id"], st), daemon=True, name="hook-fix").start()
            return


def _fix_bg(cid, st):
    try:
        c = db.get_clip(cid)
        if c:
            fix(c, st)
    except Exception:
        traceback.print_exc()
    finally:
        autopost._running.clear()


# ---------------------------------------------------------------- a new hook

def _note(c, seen):
    """What the hook writer is told about the hooks that failed."""
    k = autopost.check_of(c) or {}
    cap = json.loads(c.get("cap") or "null") or {}
    why = next((s["why"] for s in k.get("scores") or [] if s.get("why")), "") or "; ".join(k.get("problems") or [])
    lines = [f"\"{cap.get('main') or cap.get('title') or ''}\" ({why[:240]})"] + [f"\"{h}\" ({w[:160]})" for h, w in seen[-3:]]
    return ("These hooks for this clip were turned down by a fact check: " + "; ".join(lines) + ". Write 10 different ones. "
            "Each must name the specific thing that really happens in the transcript, so a viewer who watches to the end "
            "agrees it was true. Don't write \"said that\" without saying about what, and don't guess who did it.")


def _better(c, st, ask, write, seen):
    """One round of new hooks. -> the clip's new caption with a hook the AI judge accepts, or None. Every hook that
    failed is added to `seen` with the reason."""
    import rules
    k = autopost.check_of(c) or {}
    proj = db.get_project(c["project_id"]) or {}
    ctx = rules.context_for_project(proj) if proj else {}
    camp = (ctx or {}).get("campaign")
    tags = rules._hashtags(camp.get("hashtags")) if camp else []
    names, who = autopost.names_for(c, proj), autopost.who_for(c, proj)
    bar = autopost.confidence_bar(autopost.settings(st=st))
    old = json.loads(c.get("cap") or "null") or {}
    cap = write(c, _note(c, seen), ctx)
    if cap.get("writer") != "ai":
        raise RuntimeError("the hook writer didn't answer")
    if old.get("attribution") and not cap.get("attribution"):
        cap["attribution"] = old["attribution"]
    if old.get("hooks"):
        cap["hooks"] = old["hooks"]
    import captions
    for o in (cap.get("options") or [{"text": cap.get("main")}])[:OPTIONS]:
        new = {**cap, "main": o["text"], "title": captions._title_case(o["text"])}
        if new["title"] == old.get("title"):
            continue
        bad = autopost.rule_problems(c, new, tags, names)
        if bad:
            seen.append((o["text"], bad[0]))
            continue
        s = autopost.score_hook(ask, c.get("transcript") or "", k.get("screen") or "not known", new["title"], new["main"], who, 0.1)
        if s["misleading"] or min(s[x] for x in autopost.SCORE_KEYS) < bar:
            seen.append((o["text"], s["why"]))
            continue
        return new
    return None


def _write(st):
    import localai
    import pipeline
    host, model = localai.pick(st, "writer")
    return lambda c, note, ctx: pipeline.clip_hook_and_caption(
        c.get("transcript") or "", c.get("title") or "", host, model, pipeline._json(c.get("judge")), None, "", ctx, note=note)


def fix(c, st, ask=None, write=None):
    """New hooks for a clip whose hook failed the check. A hook that passes goes on the clip, which is rendered again if
    the hook is burned in; if none does, the clip leaves the queue."""
    import localai
    import pipeline
    ask = ask or autopost.asker(*localai.pick(st, "writer"))
    write = write or _write(st)
    seen, new, tries = [], None, c.get("hook_tries") or 0
    while new is None and tries < TRIES:
        try:
            new = _better(c, st, ask, write, seen)
        except (TimeoutError, OSError, RuntimeError):
            # the AI is busy, stopped or wrote nothing usable: leave the clip for 6 hours (autopost.RECHECK) before the
            # next round. It still counts, so a clip the AI can't write for doesn't stay forever.
            traceback.print_exc()
            k = {**(autopost.check_of(c) or {}), "retry": True, "checked": time.time()}
            db.update("clips", c["id"], autocheck=json.dumps(k), hook_tries=tries + 1)
            return False
        tries += 1
        db.update("clips", c["id"], hook_tries=tries)
    now = db.get_clip(c["id"])
    if not now or now.get("mine") or now.get("decision") or now.get("cap") != c.get("cap") or now["status"] != "ready":
        return False                  # you got to it first
    if new is None:
        last = seen[-1][1] if seen else ""
        let_go(c["id"], "The AI couldn't write a hook that's true to the clip. " + _sentence(last))
        return False
    upd = {"cap": json.dumps(new), "title": new["title"]}
    cards = pipeline._json(c.get("cards"), []) or []
    if not cards:                     # no hook burned onto the video: nothing to render
        db.update("clips", c["id"], **upd)
        return True
    cards[0] = {**cards[0], "text": new["title"]}
    _fixing.add(c["id"])
    pipeline.snapshot_current(c["id"])
    db.update("clips", c["id"], cards=json.dumps(cards), status="queued", **upd)
    pipeline.submit(_render, c, prio=3)
    return True


def _render(before):
    """Render the clip with its new hook. If that can't be done (the footage is gone), the old video still has the old
    hook on it, so its old caption goes back too and the clip leaves the queue."""
    import pipeline
    cid = before["id"]
    try:
        pipeline._length_fixed.add(cid)       # a failed render goes back to the video it had
        pipeline.render_clip_row(cid)
        c = db.get_clip(cid)
        if c and (c.get("version") or 0) <= (before.get("version") or 0):
            db.update("clips", cid, cap=before["cap"], cards=before["cards"], title=before["title"], status="ready",
                      file=before["file"], error=None)
            let_go(cid, GONE)
    finally:
        pipeline._length_fixed.discard(cid)
        _fixing.discard(cid)


# ---------------------------------------------------------------- for the dashboard

def state(user_id, now=None):
    """What the AI is doing with the queue, and what it took out in the last KEEP_HOURS (newest first)."""
    now = now or time.time()
    st = db.get_settings(user_id)
    cfg = autopost.settings(st=st)
    active = on(cfg) and bool(db.get_connection(user_id, "youtube")) and _ai_ready(st)
    n = {"posting": 0, "checking": 0, "fixing": len(_fixing)}
    if active:
        for c in waiting(user_id):
            act, _why = verdict(c, cfg, now)
            n["fixing" if act == "fix" else "posting" if autopost.passed(c, cfg) else "checking"] += act != "remove"
    out = db.q("SELECT c.id, c.title, c.score, c.version, c.thumb, c.let_go, c.let_go_why, c.cleared FROM clips c JOIN projects p "
               "ON p.id=c.project_id WHERE p.user_id=? AND c.let_go IS NOT NULL AND c.let_go>=? ORDER BY c.let_go DESC, c.score DESC",
               (user_id, now - KEEP_HOURS * 3600))
    return {"on": active, **n, "taken_out": [
        {"id": c["id"], "title": c["title"], "score": c["score"], "version": c["version"], "has_thumb": bool(c["thumb"]),
         "at": c["let_go"], "why": c["let_go_why"], "until": c["let_go"] + KEEP_HOURS * 3600} for c in out]}
