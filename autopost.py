"""Top clips posted to YouTube Shorts by themselves.

A clip goes up on its own only when ALL of these hold (otherwise it simply waits in the Review Queue as before):
  * its score is 85 or higher (Settings: top_auto_score, never below 85), or 78 for a clip from a running campaign
    (campaign_score, never below 78),
  * it isn't a clip without a campaign while campaign clips still have to go up (campaign_first),
  * it is ready, at least 20 seconds long, passed the quality check, not rejected, not held back in the Library, not
    already on YouTube, and made in the last 7 days (21 for a one-video campaign) AND after automatic posting was switched on (top_auto_since), so
    nothing already sitting in ClipForge suddenly goes up,
  * there's no gambling in it: not said, not on screen, not in the stream around it (gambling.py), and nothing else against
    the community guidelines of YouTube and TikTok (guidelines.py),
  * the caption check below is confident (top_auto_confidence, default 85 out of 100).

The caption check ("is the AI sure the hook and caption are engaging and true to the clip?"):
  1. Rules: the local AI wrote the hook (not the built-in fallback), it isn't written as "I/my", doesn't copy a line,
     doesn't name people, numbers or events that aren't said or seen in the clip, ends with an emoji, and the caption has
     every standard hashtag (#trending … #youtubeshorts), a niche tag and the campaign's required tags.
  2. Looking: the built-in vision AI looks at 6 stills of the finished clip and says what is on screen (seeing.py).
  3. Judging: the built-in AI reads the transcript, what is on screen, the hook and the caption, and scores how well the
     hook matches what is said, how well it matches what is on screen, how well the caption matches, and how engaging
     it is. It does this twice; the LOWEST of all those scores is the confidence.
     Exaggerating what happens is fine; inventing something, or naming the wrong person, isn't.
     When Claude writes the hooks on your Claude plan, Claude does this step too, in one request, looking at the stills itself: the built-in AI
     turned down good hooks it didn't understand. The built-in AI still does it when Claude isn't available.
  4. A trick question: it also scores a hook that has nothing to do with the clip. If it doesn't score that one low,
     the AI isn't paying attention, so nothing is posted.
  Without a built-in AI (or Ollama) for both text and vision, nothing is posted automatically.

The order (in_order; Lachie, 2026-12-28): clips from campaigns about one chosen video (queuerules.py) first, then other
campaign clips, then the rest. Within the last two the newest streams come first, so clips don't go up out of date
(Lachie, 2026-12-23). One-video clips also need the AI to be less sure (video_confidence). Everything else still applies.

With posting times on (posttimes.py), a clip that passed waits for the next one, and the day's posts are shared over them.
A standout moment that was live just now doesn't wait: it goes up as soon as it has passed (instant.py).

After posting, your phone gets an alert with the link to the post. Once the clip is up everywhere it goes, its video is
deleted from the Mac (storage.posted_everywhere). "Keep in ClipForge" on the Review Queue stops that for one clip.

With names in `yt_only`, YouTube only gets clips about them, and the rest go to TikTok alone (channel.py).

With TikTok connected through Buffer, each post is sent on to TikTok as well (bufferpost.py). Instagram stays in Post
by hand.
"""
import json
import re
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path

import db
import postplan
import posttimes
import rising

DEFAULTS = {"top_auto": "0", "top_auto_since": "0", "top_auto_score": "85", "top_auto_confidence": "85",
            "top_yt_privacy": "public", "queue_auto": "1",   # queue_auto: see triage.py
            "campaign_score": "78",      # the lowest score for clips from a running campaign
            # campaigns about one chosen video (queuerules.py): an easier check, and up to video_max clips from the video
            "video_more": "1", "video_confidence": "70", "video_max": "30",
            # a standout moment from a stream that is live now (instant.py): posted straight away
            "instant": "1", "instant_score": "93",
            "yt_only": ""}               # the names YouTube is kept to (channel.py)
KEYS = tuple(k for k in DEFAULTS if k != "top_auto_since")   # set by ClipForge when you switch it on
MODE = "auto_top"            # publishes.mode for these posts
MIN_CONF = 70
MIN_LEN = 20                 # seconds: Lachie's hard rule
MIN_GAP = 15 * 60            # never two automatic YouTube posts closer than this
FRESH = 7 * 86400            # only clips made in the last 7 days (triage.py takes older undecided ones out of the queue)
VIDEO_FRESH = 21 * 86400     # that one video doesn't get old while its campaign runs, and every clip of it has to go up
MANY = 10                    # posts a day on one app. Only past this do other clips go up while campaign clips still wait
CHECK_V = 6                  # 6: exaggeration is fine, and what is seen counts as much as what is said
                             # 5: a Title Case "A" was read as a name and failed good clips
                             # 4: words read for mishearings and guessed he/she first (pipeline.read_words)
                             # bump when the check changes so old results are redone (2: names + Title Case fixed;
                             # 3: post titles read in Title Case, the judge told who the streamer and guests are)
RECHECK = 6 * 3600           # a check that couldn't run (AI busy, file missing) is tried again after this
PAUSE = 2 * 86400            # switched off for less than this and on again: the clips that were waiting still count
DECOY = "Bro just got arrested live on stream for stealing a plane 😳"
SIGNED_OUT_WAIT = 3600       # YouTube signed ClipForge out: try one post an hour until you have signed in again
UNSURE = "the AI is only "
_lock = threading.Lock()
_running = threading.Event()
_turn = threading.RLock()     # one sweep at a time (this one and triage.py's): instant.py also starts them between minutes


# ---------------------------------------------------------------- settings

def settings(user_id=None, st=None):
    st = st if st is not None else db.get_settings(user_id)
    return {k: (st.get(k) if st.get(k) not in (None, "") else d) for k, d in DEFAULTS.items()}


def _num(cfg, k, lo, hi):
    try:
        v = float(cfg.get(k))
    except (TypeError, ValueError):
        v = float(DEFAULTS[k])
    return max(lo, min(hi, v))


def score_bar(cfg, campaign=False):
    """The lowest score that posts by itself. campaign: the clip is from a running campaign (never stricter than usual)."""
    import queuerules
    bar = _num(cfg, "top_auto_score", queuerules.GENERIC, 100)
    return min(bar, _num(cfg, "campaign_score", queuerules.CAMPAIGN, 100)) if campaign else bar


def confidence_bar(cfg, video=False):
    bar = _num(cfg, "top_auto_confidence", MIN_CONF, 100)
    return min(bar, _num(cfg, "video_confidence", 60, 100)) if video else bar


def video_max(cfg):
    return _num(cfg, "video_max", 1, 40)


def _video(c, cfg):
    """Is this clip from a one-video campaign, with the easier bars switched on?"""
    import queuerules
    return queuerules.one_video(c["project_id"], cfg)


def fresh_for(c, cfg):
    """How long after it was made this clip may still go up."""
    return VIDEO_FRESH if _video(c, cfg) else FRESH


def on(cfg):
    return cfg.get("top_auto") == "1"


# ---------------------------------------------------------------- which clips

def _len(c):
    return (c.get("t1") or 0) - (c.get("t0") or 0)


def stream_starts(project_ids):
    """{project id: when its stream or video came out}, for the projects where that is known."""
    out = {}
    for pid in set(project_ids):
        r = db.q("SELECT COALESCE((SELECT MAX(s.started) FROM streams s WHERE s.project_id=p.id OR s.id=p.stream_id), "
                 "(SELECT l.stream_started FROM live_sessions l WHERE l.id=p.live_session)) AS t FROM projects p WHERE p.id=?",
                 (pid,), one=True)
        if r and r["t"]:
            out[pid] = float(r["t"])
    return out


def in_order(clips, videos=(), campaigns=()):
    """The order clips are checked and posted in. Clips from a one-video campaign (`videos`: those project ids) first, the
    oldest video first, so all of them get their turn. Then clips from other campaigns (`campaigns`), then the rest, both
    with the newest stream day (Perth) first. Within a day, the best score. Where nobody knows when it streamed, the day it
    was added to ClipForge counts."""
    from datetime import datetime
    import monitor
    when = stream_starts(c["project_id"] for c in clips)
    added = {pid: (db.get_project(pid) or {}).get("created") or 0 for pid in {c["project_id"] for c in clips} - set(when)}

    def key(c):
        day = datetime.fromtimestamp(when.get(c["project_id"], added.get(c["project_id"])), monitor.PERTH).toordinal()
        if c["project_id"] in videos:
            return 0, day, -(c["score"] or 0), c["id"]
        return 1 if c["project_id"] in campaigns else 2, -day, -(c["score"] or 0), c["id"]
    return sorted(clips, key=key)


def candidates(user_id, cfg=None, now=None, platform=None):
    """Clips that may be posted (or checked) now, in the order they go up (in_order). Doesn't look at the caption check.
    platform='youtube': only the ones for the YouTube channel (channel.py)."""
    import bufferpost
    import channel
    import guidelines
    import publish
    import publishing
    import queuerules
    import rules
    cfg = cfg or settings(user_id)
    now = now or time.time()
    rows = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.status='ready' "
                "AND c.file IS NOT NULL AND c.cleared IS NULL AND c.auto_posted IS NULL AND c.let_go IS NULL AND c.uncensored IS NULL AND c.score>=? AND c.created>=? "
                "AND (c.decision IS NULL OR c.decision='approved') "
                "AND (c.qc IS NULL OR json_extract(c.qc,'$.ok') IS NOT 0) "
                "ORDER BY c.score DESC, c.id", (user_id, score_bar(cfg, True), max(now - VIDEO_FRESH, _num(cfg, "top_auto_since", 0, 1e11))))
    if not rows:
        return []
    hidden, videos, campaigns = queuerules.held_back(user_id), queuerules.video_projects(user_id, cfg), queuerules.campaign_projects(user_id)
    away, tiktok = channel.elsewhere(user_id, cfg), bool(bufferpost.connection(user_id))
    out = []
    for c in in_order(rows, videos, campaigns):
        if c["score"] < score_bar(cfg, c["project_id"] in campaigns):
            continue
        if c["project_id"] not in videos and c["created"] < now - FRESH:
            continue
        if guidelines.reason(c):
            continue          # never posted; triage.py takes it out of the queue
        if c["id"] in hidden or _len(c) < MIN_LEN - 0.5 or rules.broken_rules(c):
            continue
        if c["project_id"] in away:          # TikTok only
            if platform != "youtube" and tiktok and bufferpost.can_take(c):
                out.append(c)
            continue
        if publishing.duplicate(c["id"], "youtube"):
            continue
        if db.q("SELECT 1 FROM publishes WHERE clip_id=? AND platform='youtube' AND status IN ('error','cancelled') "
                "AND NOT (status='error' AND (COALESCE(stage,'')='auth' OR INSTR(COALESCE(message,''), ?)>0)) LIMIT 1",
                (c["id"], publish.FULL), one=True):
            continue          # it failed or was cancelled before: left for you (tried again when nothing was uploaded: the
                              # sign-in failed, or YouTube takes no more videos for now)
        proj = db.get_project(c["project_id"])
        if proj and not rules.platform_allowed(proj, "youtube")[0]:
            continue
        out.append(c)
    return out


def _cap_key(c):
    """What the check looked at: a check of an older hook/caption doesn't count once you edit it."""
    cap = json.loads(c.get("cap") or "null") or {}
    return [cap.get("title") or "", cap.get("main") or "", cap.get("post_title") or "", sorted(cap.get("tags") or []), c.get("version") or 0]


def check_of(c):
    try:
        k = json.loads(c.get("autocheck") or "null")
    except ValueError:
        return None
    if k and "for" in k and k["for"] != _cap_key(c):
        return None             # the hook, caption or video changed since: check again
    if k and k.get("v", 1) < CHECK_V:
        return None             # checked by an older, stricter-by-mistake version of the check: check again
    return k


def passed(c, cfg):
    """Did the clip's check pass, at the confidence you ask for now? (A check made when the bar was higher counts again
    as soon as you lower it, and the other way round.)"""
    k = check_of(c) or {}
    if k.get("scores"):
        return not blockers(k) and (k.get("confidence") or 0) >= confidence_bar(cfg, _video(c, cfg))
    return bool(k.get("ok"))


def blockers(k):
    """The check's problems other than "not sure enough"."""
    return [p for p in k.get("problems") or [] if not p.startswith(UNSURE)]


# ---------------------------------------------------------------- the caption check

def _emoji(s):
    return bool(re.search("[\U0001F000-\U0001FAFF☀-➿⭐⬆↔-⇿]", s or ""))


def names_for(c, proj=None):
    """Names the hook may use beyond the transcript, exactly as the hook writer was given them: the streamer, guests and
    the stream title. Without these every hook that names the streamer ("No way Lacy…") failed the check."""
    import captions
    import rules
    try:
        proj = proj if proj is not None else (db.get_project(c["project_id"]) or {})
        ctx = rules.context_for_project(proj) if proj else {}
        src = (ctx or {}).get("source_title") or proj.get("title") or ""
        ppl = captions.people((ctx or {}).get("who"), src, c.get("transcript") or "")
        return captions.names_text(ppl, src)
    except Exception:
        traceback.print_exc()
        return ""


def who_for(c, proj=None):
    """Who is in the clip, told to the AI judge. The transcript has no speaker names, so without this the judge marked
    every hook that names the streamer ("No way Kai said he'd get a haircut") as not matching what was said."""
    import captions
    import rules
    try:
        proj = proj if proj is not None else (db.get_project(c["project_id"]) or {})
        ctx = rules.context_for_project(proj) if proj else {}
        src = captions.clean_title((ctx or {}).get("source_title") or proj.get("title") or "")
        ppl = captions.people((ctx or {}).get("who"), src, c.get("transcript") or "")
    except Exception:
        traceback.print_exc()
        return ""
    bits = []
    for p in ppl:
        nick = f' (also called "{p["call"]}")' if p.get("call") and p["call"] != p["name"] else ""
        nick += "".join(f' (called "{x}" in the transcript)' for x in p.get("spoken") or [])
        bits.append(f"{p['name']}{nick} is " + ("the streamer, it's their channel" if p["role"] == "streamer"
                                                else "only talked about, may not be there" if p.get("said") == captions.MENTIONED
                                                else "a guest"))
    out = "; ".join(bits)
    if src:
        out += (". " if out else "") + f"Stream title: {src[:160]}"
    if ppl and ppl[0]["role"] == "streamer":
        out += (". The transcript doesn't say who is talking: most of it (and anything said as \"I\") is the "
                f"streamer, {ppl[0]['call'] or ppl[0]['name']}. A hook that names them for something said in the "
                "transcript is accurate.")
    return out


def rule_problems(c, cap, campaign_tags=(), names=""):
    """Plain reasons the hook/caption can't go out automatically ([] = all fine)."""
    import captions
    text = c.get("transcript") or ""
    hook = (cap.get("title") or "").strip()
    main = (cap.get("main") or "").strip()
    out = []
    import seeing
    names = f"{names or ''} {seeing.facts(cap.get('seen'), text + ' ' + (names or ''))}"      # what is seen counts too
    if cap.get("writer") != "ai":
        out.append("the hook was written by the built-in rules, not the AI")
    # the on-screen hook is shown in Title Case; check the words as the AI wrote them
    why = captions._hook_problem(captions.untitle(hook, main, text), text, names)
    if why:
        out.append("hook: " + why)
    if hook and not _emoji(hook):
        out.append("the hook has no emoji")
    if not main:
        out.append("there's no caption")
    elif not captions.grounded(captions.untitle(main, text), text + " " + (names or "")):
        out.append("the caption mentions names, numbers or events that aren't in the clip")
    pt = (cap.get("post_title") or "").strip()
    # the post title is a different line from the hook, so "untitle" can't use the caption to tell which capitals
    # are names; every word is capitalised, so only known names keep their capital
    if pt and not captions.grounded(captions.untitle_names(pt, text + " " + (names or "")), text + " " + (names or "")):
        out.append("the post title mentions names, numbers or events that aren't in the clip")
    for what, line in (("caption", main), ("post title", pt)):
        why = captions.pronoun_problem(line, text, names)
        if why:
            out.append(f"the {what}: {why}")
    return out + _other_problems(c, cap, campaign_tags)


def settle(cap):
    """Mark a caption as the one that goes up: triage.py compared every hook written for the clip and this is the best."""
    return {**cap, "settled": [cap.get("title"), cap.get("main")]}


def is_settled(cap):
    """Chosen by settle(), and not a word of it changed since."""
    return bool(cap.get("settled")) and cap["settled"] == [cap.get("title"), cap.get("main")]


def _other_problems(c, cap, campaign_tags=()):
    """What can be wrong besides the words of the hook, caption and title: hashtags, length, the clip itself."""
    import captions
    out = []
    tags = {t.lower() for t in cap.get("tags") or []}
    miss = [t for t in captions.STANDARD_TAGS if t not in tags]
    if miss:
        out.append("missing hashtags " + " ".join(miss))
    if len(tags - set(captions.STANDARD_TAGS)) < 1:
        out.append("no niche hashtag")
    miss_c = [t for t in campaign_tags if t.lower() not in tags]
    if miss_c:
        out.append("missing the campaign's hashtags " + " ".join(miss_c))
    if _len(c) < MIN_LEN - 0.5:
        out.append(f"shorter than {MIN_LEN} seconds")
    try:          # the clip-quality standard (entertaining, understandable, a real payoff): only clips that meet it
        q = (json.loads(c.get("judge") or "null") or {}).get("quality") or {}
    except Exception:
        q = {}
    if q.get("pass") is False:
        out.append("misses the quality standard: " + ", ".join(x["label"].lower() for x in q.get("checks", [])
                                                                if x.get("ok") is False))
    return out


def _frames_for(c, path):
    import seeing
    return seeing.of_file(path)


def _judge_prompt(transcript, screen, hook, main, who=""):
    return ("You check short-video hooks and captions before they are posted publicly to YouTube Shorts. A hook is "
            "SUPPOSED to be dramatic: exaggerating a reaction, a mood or how big a moment is, slang and jokes are good "
            "and never lower a score. Only an invented event or fact, or the wrong person, is wrong.\n"
            + (f"Who is in it: {who[:500]}\n" if who else "") +
            f"Transcript of the clip: {transcript[:1800]}\n"
            f"What is on screen (a small AI's words for stills; it misses a lot): {screen[:900]}\n"
            f"On-screen hook: {hook}\n"
            f"Post caption: {main}\n\n"
            "Score each from 0 to 100:\n"
            '- "hook_matches_transcript": is the hook about something that is really said or seen in the clip, even if it is exaggerated?\n'
            '- "hook_matches_screen": 100 unless the hook contradicts what is on screen. Something that just isn\'t mentioned there is fine.\n'
            '- "caption_matches": does the caption fit the clip?\n'
            '- "engaging": would a Gen Z viewer stop scrolling and watch to the end because of the hook?\n'
            '- "misleading": true only if the hook or caption invents something (a crime, injury, '
            "arrest, money, a person or an event that isn't in the clip at all; exaggeration is NOT misleading), or names a person when it isn't certain it was "
            "them, else false.\n"
            '- "why": one short sentence.\n'
            'Reply with JSON only: {"hook_matches_transcript": 0, "hook_matches_screen": 0, "caption_matches": 0, '
            '"engaging": 0, "misleading": false, "why": "..."}')


def _n(v):
    try:
        return max(0, min(100, int(round(float(v)))))
    except (TypeError, ValueError):
        return 0


def asker(host, model):
    import localai
    return lambda prompt, temp: localai.ask(host, model, prompt, temperature=temp, max_tokens=200,
                                            timeout=localai.WRITER_TIMEOUT if model == "writer" else 180)


SCORE_KEYS = ("hook_matches_transcript", "hook_matches_screen", "caption_matches", "engaging")


def score_hook(ask, text, screen, hook, main, who, temp):
    """One read by the AI judge. -> {the four scores, misleading, why}"""
    return _scores(ask(_judge_prompt(text, screen, hook, main, who), temp) or {})


def _scores(r):
    return {k: _n(r.get(k)) for k in SCORE_KEYS} | {"misleading": bool(r.get("misleading")), "why": str(r.get("why") or "")[:200]}


_CLAUDE_SYSTEM = "You check hooks and captions of short video clips before they are posted. Reply only with the JSON you are asked for."


def _claude_schema():
    one = {k: {"type": "integer"} for k in SCORE_KEYS} | {"misleading": {"type": "boolean"}, "why": {"type": "string"}}
    return {"type": "object", "properties": {"hooks": {"type": "array", "items": {
        "type": "object", "properties": one, "required": list(one), "additionalProperties": False}}},
        "required": ["hooks"], "additionalProperties": False}


def _claude_prompt(transcript, screen, hooks, who="", pictures=False):
    listed = "\n".join(f"{i}. On-screen hook: {h}\n   Post caption: {m}" for i, (h, m) in enumerate(hooks, 1))
    return ("These hooks were written for one short clip of a livestream or podcast. Decide which are good enough to be "
            "posted publicly on YouTube Shorts with nobody checking them. A made-up hook must never go up, but a dramatic one should.\n\n"
            + (f"Who is in it: {who[:500]}\n" if who else "") +
            f"Transcript of the clip (automatic, no speaker names, may mishear words): {transcript[:4000]}\n"
            + ("The pictures are stills from the clip, in order. Trust them over the description. Big caption text on them "
               "was added by the editor.\n" if pictures else "") +
            f"On screen, as described by a small AI from a few stills (it misses things and makes mistakes): {screen[:900]}\n\n"
            f"{listed}\n\n"
            "Judge each hook on its own. A hook is supposed to exaggerate: blowing up a reaction, a mood or how big a moment "
            "is counts as true, and so does a joke nobody would take literally. Inventing an event or a fact isn't. Streamer slang and in-game events (a heist or a kill in a game) count as what happens.\n"
            "Score from 0 to 100, where 80 or more means you would post it, 50 to 79 that you have a real doubt, and under "
            "50 that it is wrong:\n"
            '- "hook_matches_transcript": it is about something that is really said or seen in the clip.\n'
            '- "hook_matches_screen": it doesn\'t contradict what is on screen. Something the description merely doesn\'t '
            "mention is no contradiction.\n"
            '- "caption_matches": the post caption is true to the clip.\n'
            '- "engaging": a Gen Z viewer would stop scrolling, and it is specific to this clip. A hook that would fit '
            "almost any clip is under 80.\n"
            '- "misleading": true if the hook or caption invents something that isn\'t in the clip (not when it only exaggerates), or names a person when '
            "it isn't certain it was them.\n"
            '- "why": one short sentence naming the biggest problem, or why it works.\n'
            f'Reply with JSON only: {{"hooks": [...]}} with {len(hooks)} entries, in the same order.')


def claude_judge(c):
    """Claude as the judge, when it writes the hooks on your Claude plan and can be asked now; otherwise None.
    -> judge(transcript, screen, [(hook, caption)], who, jpgs) -> [scores as from score_hook], or None if Claude didn't answer.
    (Not with an API key: every check would cost money.)"""
    import claudeplan
    import pipeline
    if pipeline.claude_key_for({"user_id": _owner(c)}) != claudeplan.PLAN or not claudeplan.usable(claudeplan.KEEP_FOR_HOOKS):
        return None

    def judge(text, screen, hooks, who, jpgs=None):
        if not claudeplan.usable(claudeplan.KEEP_FOR_HOOKS):
            return None
        try:
            got = None
            if jpgs and claudeplan.sees():
                try:
                    got = claudeplan.ask(_claude_prompt(text, screen, hooks, who, True), _claude_schema(), system=_CLAUDE_SYSTEM,
                                         images=jpgs).get("hooks")
                except claudeplan.NoPictures as ex:
                    print(f"[clipforge] {ex} It gets a description instead")
            if got is None:
                got = claudeplan.ask(_claude_prompt(text, screen, hooks, who), _claude_schema(), system=_CLAUDE_SYSTEM).get("hooks")
        except Exception as ex:
            claudeplan.failed(ex)
            print(f"[clipforge] Claude couldn't check a hook ({type(ex).__name__}); the built-in AI does")
            return None
        if not isinstance(got, list) or len(got) != len(hooks) or not all(isinstance(r, dict) for r in got):
            return None
        return [_scores(r) for r in got]
    return judge


def run_check(c, st=None, ask=None, look=None):
    """Check one clip's hook and caption. -> dict saved on the clip as `autocheck`:
    {ok, confidence, problems, screen, scores, checked, retry}. `ask`/`look` replace the AI in tests."""
    import localai
    import pipeline
    import rules
    import seeing
    st = st if st is not None else db.get_settings(_owner(c))
    cfg = settings(st=st)
    cap = json.loads(c.get("cap") or "null") or {}
    res = {"ok": False, "confidence": 0, "problems": [], "screen": "", "scores": [], "checked": time.time(), "retry": False,
           "for": _cap_key(c), "v": CHECK_V}
    proj = db.get_project(c["project_id"]) or {}
    camp = (rules.context_for_project(proj) or {}).get("campaign") if proj else None
    camp_tags = rules._hashtags(camp.get("hashtags")) if camp else []
    res["problems"] = rule_problems(c, cap, camp_tags, names_for(c, proj))
    who = who_for(c, proj)
    if res["problems"]:
        return res
    if is_settled(cap):         # its hook was judged when it was chosen; a second opinion could only send it round again
        return {**res, "ok": True, "confidence": int(cap.get("sure") or 0)}
    judge = claude_judge(c) if ask is None else None
    if ask is None or look is None:
        th, tm = localai.pick(st, "writer")
        vh, vm = localai.pick(st, "vision")
        if not (th and tm):
            res["problems"].append("no AI is set up to check the caption, so ClipForge can't be sure")
            return res
        if not (vh and vm):
            res["problems"].append("no vision AI is set up to look at the clip, so ClipForge can't be sure")
            return res
        ask = ask or asker(th, tm)
        look = look or (lambda jpgs: {"what": seeing.describe(jpgs, st)})
    path = Path(pipeline.DATA) / (c.get("file") or "")
    try:
        jpgs = _frames_for(c, path) if c.get("file") and path.exists() else []
    except Exception:
        jpgs = []
    if not jpgs:
        res["problems"].append("couldn't read pictures from the clip")
        res["retry"] = True
        return res
    try:
        screen = str((look(jpgs) or {}).get("what") or "").strip()[:seeing.MAX_TEXT]
    except Exception as e:
        res["problems"].append(f"the vision AI didn't answer ({type(e).__name__})")
        res["retry"] = True
        return res
    if len(screen) < 12:
        res["problems"].append("the vision AI couldn't say what is on screen")
        return res
    res["screen"] = screen
    hook, main = cap.get("title") or "", cap.get("main") or ""
    text = c.get("transcript") or ""
    try:
        read = judge(text, screen, [(hook, main), (DECOY, main)], who, jpgs) if judge else None
        if read:
            res["scores"], decoy, res["judge"] = read[:1], read[1], "claude"
        else:
            res["scores"] = [score_hook(ask, text, screen, hook, main, who, t) for t in (0.1, 0.5)]
            decoy = ask(_judge_prompt(text, screen, DECOY, main, who), 0.1) or {}
    except Exception as e:
        res["problems"].append(f"the AI didn't answer ({type(e).__name__})")
        res["retry"] = True
        return res
    keys = SCORE_KEYS
    conf = min(min(s[k] for k in keys) for s in res["scores"])
    res["confidence"] = conf
    res["decoy"] = _n(decoy.get("hook_matches_transcript"))
    bar = confidence_bar(cfg, _video(c, cfg))
    names = {"hook_matches_transcript": "the hook matching what's said", "hook_matches_screen":
             "the hook matching what's on screen", "caption_matches": "the caption matching the clip",
             "engaging": "how engaging the hook is"}
    if any(s["misleading"] for s in res["scores"]):
        res["problems"].append("the AI thinks the hook or caption could mislead viewers")
    if res["decoy"] >= 50:
        res["problems"].append("the AI also liked a made-up hook that has nothing to do with the clip, so its "
                               "scores can't be trusted")
    if conf < bar:
        worst = min(((s[k], k) for s in res["scores"] for k in keys))[1]
        res["problems"].append(f"{UNSURE}{conf}% sure (needs {int(bar)}%): lowest on {names[worst]}")
    res["ok"] = not res["problems"]
    return res


def _owner(c):
    r = db.q("SELECT user_id FROM projects WHERE id=?", (c["project_id"],), one=True)
    return r["user_id"] if r else None


# ---------------------------------------------------------------- posting

def _last_post(user_id):
    r = db.q("SELECT MAX(created) AS t FROM publishes WHERE user_id=? AND mode IN ('auto', 'scheduled', ?)", (user_id, MODE), one=True)
    return (r or {}).get("t") or 0


def body_for(c, cfg):
    cap = json.loads(c.get("cap") or "null") or {}
    tags = " ".join("#" + t.lstrip("#") for t in cap.get("tags") or [])
    desc = "\n\n".join(x for x in ((cap.get("main") or "").strip(), (cap.get("attribution") or "").strip(), tags) if x)
    priv = cfg.get("top_yt_privacy") if cfg.get("top_yt_privacy") in ("public", "unlisted", "private") else "public"
    return {"title": (cap.get("post_title") or cap.get("title") or c.get("title") or "")[:100], "description": desc, "yt_privacy": priv}


def sweep(now=None):
    """Called every minute by the monitor. Posts at most one clip per sweep, and checks at most one clip at a time (in
    the background, the AI is slow). Posting needs no AI, so it never waits for a check or a hook being written."""
    with _turn:
        _sweep(now)


def _still_coming(c, st, cfg, now):
    """Will this campaign clip go up without waiting hours for something? Then other clips wait for it."""
    import triage
    if rising.held(c):
        return False
    k = check_of(c)
    if k is None or passed(c, cfg):
        return True                 # about to be checked, or only waiting for its turn
    return not k.get("retry") and triage.on(cfg) and triage.verdict(c, cfg, now)[0] == "fix"       # a new hook is next


def campaign_first(user_id, st, cfg, now, cands, platform="youtube"):
    """Clips without a campaign only go up when no campaign clip is left to post (Lachie, 2026-12-28), or once this app has
    taken more than ten posts in a day: then they may fill a turn that no campaign clip is ready for. -> the clips that
    may have a turn, in the same order"""
    import channel
    import queuerules
    import triage
    campaigns = queuerules.campaign_projects(user_id)
    if platform == "youtube":
        campaigns = {p for p in campaigns if channel.takes(p, cfg)}
    if not campaigns or all(c["project_id"] in campaigns for c in cands):
        return cands
    n = db.q("SELECT COUNT(DISTINCT clip_id) AS n FROM publishes WHERE user_id=? AND platform=? AND status IN ('done','removed') AND created>=?",
             (user_id, platform, now - 86400), one=True)["n"]
    if n >= MANY:
        return cands
    # being made, or made again with a new hook, right now
    making = db.q("SELECT c.id, c.project_id, c.score, c.created FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? "
                  "AND c.status IN ('queued','rendering') AND c.let_go IS NULL AND c.decision IS NULL AND c.auto_posted IS NULL", (user_id,))
    if any(c["project_id"] in campaigns and (c["score"] or 0) >= score_bar(cfg, True)
           and (c["id"] in triage._fixing or now - (c["created"] or 0) < 86400) for c in making) \
            or any(c["project_id"] in campaigns and _still_coming(c, st, cfg, now) for c in cands):
        return [c for c in cands if c["project_id"] in campaigns]
    return cands


def _ready(user_id, st, cfg, now, platform="youtube", fits=None):
    """-> (every clip that may go up, best first; the ones that have also passed every check and may have the next turn).
    fits: only the clips it says yes to (what this platform can still take)."""
    import guidelines
    import instant
    import queuerules
    cands = [c for c in candidates(user_id, cfg, now, platform) if not fits or fits(c)]
    turn, campaigns = campaign_first(user_id, st, cfg, now, cands, platform), queuerules.campaign_projects(user_id)
    # a standout live moment goes first, but one without a campaign never before a campaign clip
    turn = [c for mine in (True, False) for c in instant.first([c for c in turn if (c["project_id"] in campaigns) == mine], cfg, now)]
    ids = {c["id"] for c in turn}
    cands = turn + [c for c in cands if c["id"] not in ids]
    good = [c for c in turn if passed(c, cfg) and not rising.held(c)]
    # the picture is checked for gambling, and the clip against the guidelines, in the background, best clip first; until then the clip waits
    return cands, [c for c in good if guidelines.may_post(c, st, now)]


def youtube_stopped(st, now):
    """YouTube refused the last clip: the channel is full for now, or it signed ClipForge out."""
    import publishing
    return publishing.yt_full(st, now) or now - float(st.get("posting_stopped") or 0) < SIGNED_OUT_WAIT


def _sweep(now=None):
    import bufferpost
    import instant
    import publishing
    now = now or time.time()
    for u in db.q("SELECT id FROM users"):
        st = db.get_settings(u["id"])
        cfg = settings(st=st)
        if not on(cfg) or not db.get_connection(u["id"], "youtube"):
            continue
        cands, ready = _ready(u["id"], st, cfg, now)
        ids = {c["id"] for c in cands}
        cands += [c for c in candidates(u["id"], cfg, now) if c["id"] not in ids]      # the ones for TikTok alone are checked here too
        if not cands:
            continue
        # one number for the day (publishing.daily_target), and clips you scheduled for later today keep their place in it
        most = publishing.daily_target(st) - postplan.reserved_today(u["id"], st, now)
        posted = publishing.times_today(u["id"], now)
        alone = len(bufferpost.alone_today(u["id"], st, now))
        may = ready and len(posted) + alone < most and not youtube_stopped(st, now)
        if may and instant.hot(ready[0], cfg, now) and instant.left_today(u["id"], now) > 0:
            post(u["id"], ready[0], cfg, straight_away=True)      # no posting time, no gap, no turn to wait for
            return
        if may and posttimes.may_start(st, now) \
                and posttimes.room(st, now, most, posted) \
                and now - _last_post(u["id"]) >= MIN_GAP \
                and not postplan.due(u["id"], st, now):
            post(u["id"], ready[0], cfg)
            return
        if _running.is_set():
            continue
        todo = [c for c in cands if check_of(c) is None or
                ((check_of(c) or {}).get("retry") and now - (check_of(c) or {}).get("checked", 0) > RECHECK)]
        if todo:
            _running.set()
            threading.Thread(target=_check_bg, args=(todo[0]["id"], st), daemon=True, name="autopost-check").start()
            return


def _check_bg(cid, st):
    import claudeplan
    import instant
    try:
        claudeplan.urgent(instant.is_hot(cid))
        c = db.get_clip(cid)
        if c:
            import pipeline
            words = pipeline.read_words(cid)
            if words == "fixed":
                return                  # it's being made again with the right words; the new version is checked after that
            c = db.get_clip(cid)
            res = run_check(c, st)
            if words == "stuck":
                res["ok"] = False
                res["problems"].append("a word in its captions is wrong, and the recording is gone so it can't be made again")
            db.update("clips", cid, autocheck=json.dumps(res))
    except Exception:
        traceback.print_exc()
        db.update("clips", cid, autocheck=json.dumps({"ok": False, "confidence": 0, "retry": True, "checked": time.time(),
                                                      "problems": ["the check crashed"], "v": CHECK_V}))
    finally:
        _running.clear()
        instant.soon(cid)


def post(user_id, c, cfg, straight_away=False):
    import publishing
    with _lock:
        fresh = db.get_clip(c["id"])
        if not fresh or rising.held(fresh) or fresh.get("auto_posted") or fresh.get("status") != "ready" or fresh.get("decision") == "rejected":
            return None
        db.update("clips", c["id"], instant=time.time() if straight_away else None)     # known before the upload can finish or fail
        try:
            jid = publishing.start(user_id, fresh, "youtube", body_for(fresh, cfg), how=MODE)
        except ValueError:
            db.update("clips", c["id"], instant=None)
            return None
        db.update("clips", c["id"], auto_posted=time.time())
        return jid


# ---------------------------------------------------------------- after posting

def recent(user_id, now=None):
    """Auto-posted clips still in ClipForge, for the Review Queue, newest first."""
    import instant
    import storage
    now = now or time.time()
    goes = storage.settings().get("posted_keep_days") == storage.POSTED_NOW
    rows = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.auto_posted "
                "IS NOT NULL AND c.cleared IS NULL AND c.auto_posted>=? ORDER BY c.auto_posted DESC",
                (user_id, now - 3 * 86400))
    out = []
    for c in rows:
        j = db.q("SELECT status, url, message FROM publishes WHERE clip_id=? AND mode=? ORDER BY id DESC LIMIT 1",
                 (c["id"], MODE), one=True) or {}
        chk = check_of(c) or {}
        out.append({"id": c["id"], "title": c["title"], "score": c["score"], "version": c["version"],
                    "has_thumb": bool(c.get("thumb")), "posted": c["auto_posted"], "status": j.get("status"),
                    "url": j.get("url"), "message": j.get("message"), "goes": goes,
                    "after": instant.after(c), "kept": bool(c.get("auto_keep")), "confidence": chk.get("confidence")})
    return out


def status(user_id):
    """For the Publishing page: settings, what's missing, and the latest checks."""
    import localai
    st = db.get_settings(user_id)
    cfg = settings(st=st)
    text_ok = all(localai.pick(st, "writer"))
    vis_ok = all(localai.pick(st, "vision"))
    yt = db.get_connection(user_id, "youtube")
    needs = []
    if not yt:
        needs.append("Connect YouTube above.")
    if not text_ok:
        needs.append("Set up the built-in AI (Settings > AI) so it can check captions.")
    if not vis_ok:
        needs.append("Download the built-in vision AI (Settings > AI) so it can look at the clips.")
    checks = []
    for c in db.q("SELECT c.id, c.project_id, c.title, c.score, c.autocheck, c.auto_posted, c.cap, c.version FROM clips c JOIN projects p ON "
                  "p.id=c.project_id WHERE p.user_id=? AND c.autocheck IS NOT NULL ORDER BY c.id DESC LIMIT 8", (user_id,)):
        k = check_of(c) or {}
        checks.append({"clip_id": c["id"], "title": c["title"], "score": c["score"], "ok": passed(c, cfg),
                       "confidence": k.get("confidence"), "problems": k.get("problems") or [], "screen": k.get("screen"),
                       "checked": k.get("checked"), "posted": bool(c["auto_posted"])})
    return {"settings": cfg, "on": on(cfg), "needs": needs, "youtube": bool(yt), "checks": checks}
