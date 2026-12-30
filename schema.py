"""Numbered schema migrations. Each runs once, in order, and is recorded in schema_version. A migration must be safe to re-run if it was interrupted.
Add new ones to the end of MIGRATIONS; never edit or reorder one that has shipped."""
import json
import time
from pathlib import Path

import db


def _m1_permissions():
    db.x("""CREATE TABLE IF NOT EXISTS permissions(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, creator_id INTEGER NOT NULL,
      basis TEXT NOT NULL CHECK(basis IN ('campaign','direct')),
      source TEXT NOT NULL, evidence TEXT, granted TEXT, expires TEXT,
      platforms TEXT, editing TEXT, campaign_ids TEXT, status TEXT DEFAULT 'active',
      expiry_notified INTEGER DEFAULT 0, revoked_at REAL, created REAL)""")
    db.x("CREATE INDEX IF NOT EXISTS idx_perm_creator ON permissions(creator_id)")
    # Creators ticked "I have permission" before permission records existed: keep that, as a direct-permission record
    # that says where it came from, so nothing that works today stops working.
    for c in db.q("SELECT * FROM creators WHERE permission=1"):
        if db.q("SELECT id FROM permissions WHERE creator_id=?", (c["id"],), one=True):
            continue
        db.x("INSERT INTO permissions(user_id, creator_id, basis, source, evidence, granted, platforms, campaign_ids, "
             "status, created) VALUES(?,?,?,?,?,?,?,?,?,?)",
             (c["user_id"], c["id"], "campaign" if c["campaign_id"] else "direct",
              "Confirmed in ClipForge before permission records existed",
              c["permission_note"] or "", time.strftime("%Y-%m-%d", time.localtime(c["created"] or time.time())),
              "[]", f"[{c['campaign_id']}]" if c["campaign_id"] else "[]", "active", time.time()))


def _m2_link_import():
    try:
        db.x("ALTER TABLE creators ADD COLUMN link_import INTEGER DEFAULT 0")
    except Exception:
        pass        # already there (an interrupted run)


def _add_cols(table, cols):
    have = {r["name"] for r in db.q(f"PRAGMA table_info({table})")}
    for name, typ in cols:
        if name not in have:
            db.x(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")


def _m3_judge_qc():
    """Viral Judge verdict, the quality check after render, and the caption style and size per clip."""
    _add_cols("clips", (("judge", "TEXT"), ("qc", "TEXT"), ("cap_style", "TEXT"), ("cap_size", "INTEGER")))


def _m4_intel_campaigns_publishing():
    """Social Intelligence (trends, performance, score versions), campaign briefs and submissions, publishing jobs."""
    db.x("""CREATE TABLE IF NOT EXISTS trends(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, term TEXT NOT NULL, category TEXT DEFAULT 'topic',
        source TEXT NOT NULL, evidence TEXT, region TEXT, added REAL, expires REAL, active INTEGER DEFAULT 1)""")
    db.x("CREATE UNIQUE INDEX IF NOT EXISTS trends_term ON trends(user_id, term, source)")
    db.x("""CREATE TABLE IF NOT EXISTS performance(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, clip_id INTEGER NOT NULL, platform TEXT, url TEXT,
        views INTEGER, likes INTEGER, comments INTEGER, shares INTEGER, watch_pct REAL, earnings REAL,
        currency TEXT DEFAULT 'USD', note TEXT, source TEXT DEFAULT 'manual', judge_total INTEGER,
        scoring_version TEXT, recorded REAL)""")
    db.x("CREATE INDEX IF NOT EXISTS performance_clip ON performance(clip_id)")
    db.x("""CREATE TABLE IF NOT EXISTS score_versions(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT, kind TEXT, weights TEXT, trained_on INTEGER,
        metrics TEXT, active INTEGER DEFAULT 0, created REAL)""")
    _add_cols("campaigns", (("payout_type", "TEXT"), ("cpm", "REAL"), ("flat_fee", "REAL"), ("budget", "REAL"),
                            ("currency", "TEXT"), ("approval_required", "INTEGER DEFAULT 1"), ("brief", "TEXT"),
                            ("analysis", "TEXT"), ("joined", "INTEGER DEFAULT 0"), ("joined_at", "REAL"),
                            ("auto_publish_ok", "INTEGER DEFAULT 0"), ("submit_minutes", "INTEGER DEFAULT 30")))
    db.x("""CREATE TABLE IF NOT EXISTS submissions(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, campaign_id INTEGER NOT NULL, clip_id INTEGER,
        platform TEXT, post_url TEXT, status TEXT DEFAULT 'planned', posted_at REAL, submit_by REAL,
        submitted_at REAL, reminded INTEGER DEFAULT 0, views INTEGER, earnings REAL, paid_at REAL, note TEXT,
        created REAL)""")
    db.x("CREATE INDEX IF NOT EXISTS submissions_campaign ON submissions(campaign_id)")
    _add_cols("publishes", (("attempts", "INTEGER DEFAULT 0"), ("max_attempts", "INTEGER DEFAULT 3"),
                            ("next_try", "REAL"), ("stage", "TEXT"), ("mode", "TEXT"), ("opts", "TEXT"),
                            ("updated", "REAL")))


def _m5_live():
    db.x("""CREATE TABLE IF NOT EXISTS live_sessions(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT, source TEXT, creator_id INTEGER, threshold INTEGER,
        state TEXT, message TEXT, clips INTEGER DEFAULT 0, created REAL, updated REAL)""")
    # sessions that were running when the app last stopped are over
    db.x("UPDATE live_sessions SET state='stopped', message='Stopped when ClipForge closed.' WHERE state IN ('starting','live')")


def _m6_clip_profiles():
    """Clip profiles (Gaming Highlights, Podcast & Conversations, ...) picked per creator and per campaign. Empty = Viral Moments."""
    _add_cols("creators", (("clip_profile", "TEXT"),))
    _add_cols("campaigns", (("clip_profile", "TEXT"),))


def _m7_live_seen():
    _add_cols("creators", [("last_live", "REAL")])     # when the creator was last seen live (just-ended window)


def _m8_clip_profile_notes():
    """Your own instructions, things to avoid and priorities for each clip profile (replaces separate instruction profiles)."""
    db.x("""CREATE TABLE IF NOT EXISTS clip_profile_notes(
        user_id INTEGER NOT NULL, key TEXT NOT NULL, instructions TEXT, avoid TEXT, priorities TEXT, updated REAL,
        PRIMARY KEY(user_id, key))""")


def _m9_stricter():
    """The quality bar used to be 55, which let through about one clip per 10 minutes of stream, most of them rejected.
    Anyone still on that old default moves to the new, stricter one (72). A bar someone chose themselves is kept."""
    db.x("UPDATE settings SET value='72' WHERE key='quality_threshold' AND value IN ('55', '')")


def _m10_live_watch():
    """Watching creators live: which project came from which live session, and what each session covered."""
    _add_cols("projects", (("live_session", "INTEGER"),))
    _add_cols("live_sessions", (("stream_started", "REAL"), ("title", "TEXT"), ("watched", "REAL"), ("ended", "REAL"),
                                ("cuts", "INTEGER DEFAULT 0")))


def _m11_submit_page():
    """Each campaign's own submit page (e.g. the Content Rewards campaign on Whop), opened by "Submit to Content Rewards"."""
    _add_cols("campaigns", (("submit_url", "TEXT"),))


def _m12_trims():
    """Hand trims in the Review Queue: what ClipForge cut, and what you changed it to (so it can learn your cut points),
    and each clip's wide preview (the footage around it, kept small, so trimming needs no re-render to preview)."""
    db.x("""CREATE TABLE IF NOT EXISTS trims(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, clip_id INTEGER NOT NULL UNIQUE, project_id INTEGER,
        creator_id INTEGER, profile_key TEXT, auto_t0 REAL, auto_t1 REAL, t0 REAL, t1 REAL, edits INTEGER DEFAULT 1,
        created REAL, updated REAL)""")
    db.x("CREATE INDEX IF NOT EXISTS idx_trims_user ON trims(user_id)")
    _add_cols("clips", (("wide", "TEXT"),))


def _m13_top_autopost():
    """Top clips posted to YouTube Shorts by themselves (autopost.py): each clip's caption check, when it went up, and
    "Keep in ClipForge". Switched on for accounts that already have YouTube connected (Lachie asked for it on
    16 Dec 2026), counting only clips made from now on."""
    _add_cols("clips", (("autocheck", "TEXT"), ("auto_posted", "REAL"), ("auto_keep", "INTEGER DEFAULT 0")))
    now = str(int(time.time()))
    for r in db.q("SELECT DISTINCT user_id FROM connections WHERE platform='youtube'"):
        if not db.q("SELECT 1 FROM settings WHERE user_id=? AND key='top_auto'", (r["user_id"],), one=True):
            db.set_setting(r["user_id"], "top_auto", "1")
            db.set_setting(r["user_id"], "top_auto_since", now)


def _m14_uploads():
    """Uploaded videos as well as live streams: what each found video is ('stream' or 'video') and what each creator
    posts ('streams', 'videos' or 'both'), worked out on every check."""
    _add_cols("streams", (("kind", "TEXT DEFAULT 'stream'"),))
    _add_cols("creators", (("posts", "TEXT"),))


def _m15_campaign_video():
    """A campaign about one chosen video: its link, the stretch of it to clip (seconds, 0 = start / end) and the
    project that clips it."""
    _add_cols("campaigns", (("video_url", "TEXT"), ("video_from", "REAL"), ("video_to", "REAL"),
                            ("video_project_id", "INTEGER")))


def _m16_track():
    """Per creator: clip only their live streams, only their uploaded videos, or both (blank = both, the default)."""
    _add_cols("creators", (("track", "TEXT"),))


def _m17_scheduled_posts():
    """Clips you picked yourself, each given a posting time on YouTube Shorts (postplan.py)."""
    db.x("""CREATE TABLE IF NOT EXISTS scheduled_posts(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, clip_id INTEGER NOT NULL, platform TEXT DEFAULT 'youtube',
        at REAL NOT NULL, privacy TEXT, status TEXT DEFAULT 'waiting', job_id INTEGER, message TEXT, posted REAL,
        created REAL)""")
    db.x("CREATE INDEX IF NOT EXISTS idx_sched_user ON scheduled_posts(user_id, status, at)")


def _m18_schedule_manual():
    """A scheduled clip whose time you set by hand goes up then, even outside your posting hours."""
    _add_cols("scheduled_posts", (("manual", "INTEGER DEFAULT 0"),))


def _m19_schedule_redo():
    """Post a clip again in place of an older post of it (after a fix): the post it replaces, the version it waits
    for, and when ClipForge last looked whether the old post is gone from YouTube."""
    _add_cols("scheduled_posts", (("replaces_url", "TEXT"), ("min_version", "INTEGER"), ("gone_checked", "REAL")))


def _m20_edit_style():
    """How each clip was edited (editing style, zooms, sound effects, speaker colours), so ClipForge can learn which
    editing choices your approvals and views favour."""
    _add_cols("clips", (("edit", "TEXT"),))


def _m21_auto_submit():
    """When ClipForge last asked Claude to submit a posted clip on Content Rewards for you."""
    _add_cols("submissions", (("auto_asked", "REAL"),))


def _m22_triage():
    """The AI finishes the Review Queue (triage.py): when and why it took a clip out, how many times it rewrote the
    hook, and which clips are yours (you edited, trimmed, decided or put them back), which it leaves alone.
    Also Lachie's choice of 2026-12-22: post when the AI is 80% sure. The local AI scores in steps of about 10, so the
    90% he had let through hardly anything but 100%. Any other bar someone picked stays."""
    _add_cols("clips", (("let_go", "REAL"), ("let_go_why", "TEXT"), ("hook_tries", "INTEGER DEFAULT 0"),
                        ("mine", "INTEGER DEFAULT 0")))
    db.x("UPDATE settings SET value='80' WHERE key='top_auto_confidence' AND value='90'")


def _m23_fewer_alerts():
    """Lachie, 2026-12-22: only hear about clips posted to YouTube and submitted to Content Rewards."""
    db.x("UPDATE settings SET value='0' WHERE key='phone_alerts_all' AND value='1'")


def _m24_person():
    """Which channels belong to the same streamer (added by name), so a stream they broadcast on Kick, Twitch and
    YouTube at once is clipped only once."""
    _add_cols("creators", (("person", "TEXT"),))


def _m25_rising():
    """Trending streamers (rising.py): how many people watched each top channel per day, who is growing, and which
    creators ClipForge added by itself."""
    db.x("""CREATE TABLE IF NOT EXISTS rising_samples(
        user_id INTEGER NOT NULL, platform TEXT NOT NULL, ext_id TEXT NOT NULL, day TEXT NOT NULL, handle TEXT, name TEXT,
        category TEXT, total REAL, looks INTEGER, peak REAL, last REAL, PRIMARY KEY(user_id, platform, ext_id, day))""")
    db.x("""CREATE TABLE IF NOT EXISTS rising(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, platform TEXT NOT NULL, ext_id TEXT NOT NULL, handle TEXT, name TEXT,
        status TEXT DEFAULT 'watching', score INTEGER DEFAULT 0, growth REAL, viewers REAL, days INTEGER, category TEXT, why TEXT,
        created REAL, checked REAL, creator_id INTEGER, added REAL, added_viewers REAL, ended REAL, ended_why TEXT,
        UNIQUE(user_id, platform, ext_id))""")
    _add_cols("creators", (("found_by", "TEXT"),))


def _m26_resume():
    """Recordings interrupted by an update start again by themselves (pipeline._resume_interrupted). Campaign videos
    stopped by the updates of the last days are put back too: nothing else would ever restart them."""
    _add_cols("projects", (("resumes", "INTEGER DEFAULT 0"),))
    db.x("UPDATE projects SET status='queued', progress=0 WHERE status='error' AND message='Interrupted' AND created>? "
         "AND id IN (SELECT video_project_id FROM campaigns WHERE active=1 AND video_project_id IS NOT NULL) "
         "AND NOT EXISTS (SELECT 1 FROM clips c WHERE c.project_id=projects.id)", (time.time() - 3 * 86400,))


def _m27_post_times():
    """Lachie, 2026-12-22: everything posts only in the channel's recommended times. On for accounts that exist now."""
    import json
    import posttimes
    for u in db.q("SELECT id FROM users"):
        db.set_setting(u["id"], "post_times", json.dumps(posttimes.RECOMMENDED))
        db.set_setting(u["id"], "post_times_on", "1")


def _m28_gambling():
    """Gambling is never posted (gambling.py): what the vision AI saw is kept per clip. Automatic posting that was switched
    off to wait for this carries on with the clips it had when you switch it back on (app.put_settings)."""
    _add_cols("clips", (("gambling", "TEXT"),))
    for r in db.q("SELECT user_id FROM settings WHERE key='top_auto' AND value<>'1'"):
        db.set_setting(r["user_id"], "top_auto_paused", str(int(time.time())))


def _m29_gambling_look():
    """The first picture check took a neon arcade game for a casino. Clips taken out because of it are made and checked
    again, when the recording they were cut from is still there."""
    for c in db.q("SELECT c.id, c.gambling, p.source FROM clips c JOIN projects p ON p.id=c.project_id WHERE c.let_go IS NOT NULL "
                  "AND c.cleared_why='let_go' AND c.let_go_why LIKE 'Gambling: the picture shows%'"):
        if json.loads(c["gambling"] or "{}").get("v") == 1 and Path(c["source"] or "").is_file():
            db.update("clips", c["id"], let_go=None, let_go_why=None, cleared=None, cleared_why=None, gambling=None,
                      autocheck=None, status="queued")       # pipeline._requeue_renders makes the video at this start


def _m30_keep_good_clips():
    """A good clip is never deleted for its text (triage.py): when its next new hook is due, and how often its render failed."""
    _add_cols("clips", (("hook_next", "REAL"), ("render_fails", "INTEGER DEFAULT 0")))


def _m31_hook_spare():
    """The usable hooks written for a clip so far, so the best one can be used (triage.py). Never a plain title."""
    _add_cols("clips", (("hook_spare", "TEXT"),))
    db.x("UPDATE clips SET hook_tries=0, hook_next=NULL WHERE json_extract(cap,'$.writer')='plain' AND auto_posted IS NULL")


def _m32_newest_first():
    """Lachie, 2026-12-23: delete the waiting clips from 21 December and earlier (triage.clear_old does it at the first
    sweep), and don't make new ones from those streams."""
    for u in db.q("SELECT id FROM users"):
        db.set_setting(u["id"], "clear_before", "2026-12-22")
        since = db.get_settings(u["id"]).get("clip_since")
        if since is None or (since.strip() and since < "2026-12-22"):
            db.set_setting(u["id"], "clip_since", "2026-12-22")


def _m33_instant():
    """When a standout live moment was posted straight away, outside the posting times (instant.py)."""
    _add_cols("clips", (("instant", "REAL"),))


def _m34_censor():
    """clips.uncensored: 1 = made before curse words were starred out, not looked at yet (pipeline.censor_waiting does it at
    the start), 2 = the video shows one and can't be made again. NULL = fine. Nothing with a number is posted by itself."""
    _add_cols("clips", (("uncensored", "INTEGER"),))
    db.x("UPDATE clips SET uncensored=1 WHERE file IS NOT NULL AND cleared IS NULL AND let_go IS NULL")


def _m36_guidelines():
    """clips.guidelines: the AI's answer about the community guidelines (guidelines.py). clips.uncensored 3: made before
    slurs were muted in the sound, not looked at yet (pipeline.censor_waiting does it at the start)."""
    _add_cols("clips", (("guidelines", "TEXT"),))
    db.x("UPDATE clips SET uncensored=3 WHERE uncensored IS NULL AND file IS NOT NULL AND cleared IS NULL AND let_go IS NULL")


def _m35_posted_now():
    """A clip's video leaves the Mac as soon as it's posted everywhere (Lachie, 2026-12-23), instead of 1-2 hours or a week
    later. Corrected reposts were marked "keep" by ClipForge, not by you: they follow the same rule."""
    for u in db.q("SELECT id FROM users"):
        db.set_setting(u["id"], "posted_keep_days", "now")
    db.x("DELETE FROM settings WHERE key='top_keep_minutes'")
    db.x("UPDATE clips SET auto_keep=0 WHERE id IN (SELECT clip_id FROM scheduled_posts WHERE replaces_url IS NOT NULL)")


def _m37_one_daily_number():
    """One number for how many videos go up a day (Lachie, 2026-12-24). Top clips had their own ("Most a day") next to the
    one for scheduled clips and Campaign automation, and the two added up. The top clips' number is kept where they're on."""
    for u in db.q("SELECT id FROM users"):
        st = db.get_settings(u["id"])
        old = st.get("top_daily_max") or "10"
        if st.get("top_auto") == "1" or not st.get("daily_posts"):
            db.set_setting(u["id"], "daily_posts", old)
    db.x("DELETE FROM settings WHERE key IN ('top_daily_max', 'max_daily_posts')")


def _m38_campaign_tags():
    """Some campaigns want the creator's account tagged in the YouTube title and in TikTok's first line."""
    _add_cols("campaigns", (("tag_youtube", "TEXT"), ("tag_tiktok", "TEXT")))


def _m39_lowest_rating():
    """No clip rated under 75 is posted or kept (Lachie, 2026-12-27): saved bars below that move up."""
    db.x("UPDATE settings SET value='75' WHERE key IN ('video_score', 'quality_threshold', 'auto_min_score') AND value<>'' "
         "AND CAST(value AS REAL)<75")


def _m40_only_titles():
    """A campaign about one subject (GTA 6, say): only its creators' videos with these words in the title are clipped."""
    _add_cols("campaigns", (("only_titles", "TEXT"),))


def _m41_campaigns_first():
    """Campaign clips need 78 or more and other clips 85 or more (Lachie, 2026-12-28): saved bars below that move up."""
    db.x("UPDATE settings SET value='78' WHERE key IN ('quality_threshold', 'auto_min_score') AND value<>'' AND CAST(value AS REAL)<78")
    db.x("UPDATE settings SET value='85' WHERE key='top_auto_score' AND value<>'' AND CAST(value AS REAL)<85")


def _m42_tiktok_day_full():
    """A clip TikTok refused only because the day's limit was reached is sent again (clip 476, 29 December 2026)."""
    db.x("UPDATE publishes SET stage='signin' WHERE platform='tiktok' AND status='error' AND mode='auto_tt' "
         "AND message LIKE '%daily posting limit%'")


def _m44_removed_creators():
    """A removed creator's number was given to the next creator, who then seemed to own the old one's clips. Undo that."""
    db.x("UPDATE projects SET creator_id=NULL WHERE creator_id IS NOT NULL AND (creator_id NOT IN (SELECT id FROM creators) "
         "OR COALESCE(creator_name,'')<>'' AND EXISTS (SELECT 1 FROM creators c WHERE c.id=projects.creator_id "
         "AND c.name<>projects.creator_name AND c.created>projects.created+60))")
    db.x("UPDATE live_sessions SET creator_id=NULL WHERE creator_id NOT IN (SELECT id FROM creators) "
         "OR EXISTS (SELECT 1 FROM creators c WHERE c.id=live_sessions.creator_id AND c.found_by IS NULL AND c.created>live_sessions.created+60)")


MIGRATIONS = [(1, "permission records", _m1_permissions), (2, "per-creator link import switch", _m2_link_import),
              (3, "viral judge, quality check, caption styles", _m3_judge_qc),
              (4, "trends, performance, score versions, campaign submissions, publishing jobs",
               _m4_intel_campaigns_publishing),
              (5, "live clipping sessions", _m5_live), (6, "clip profiles per creator and campaign", _m6_clip_profiles),
              (7, "remember when each creator was last live", _m7_live_seen),
              (8, "your own instructions per clip profile", _m8_clip_profile_notes),
              (9, "stricter quality bar", _m9_stricter), (10, "watch creators live", _m10_live_watch),
              (11, "submit page per campaign", _m11_submit_page),
              (12, "hand trims and wide previews", _m12_trims),
              (13, "top clips posted to YouTube Shorts by themselves", _m13_top_autopost),
              (14, "clip uploaded videos as well as streams", _m14_uploads),
              (15, "campaigns about one chosen video", _m15_campaign_video),
              (16, "pick streams, videos or both per creator", _m16_track),
              (17, "clips you scheduled for YouTube Shorts", _m17_scheduled_posts),
              (18, "set a scheduled clip's time by hand", _m18_schedule_manual),
              (19, "post a fixed clip in place of its old post", _m19_schedule_redo),
              (20, "editing styles per creator type", _m20_edit_style),
              (21, "Claude submits posted clips on Content Rewards", _m21_auto_submit),
              (22, "the AI posts or deletes every clip in the Review Queue", _m22_triage),
              (23, "alerts only for YouTube posts and Content Rewards submissions", _m23_fewer_alerts),
              (24, "add a streamer by name: their channels belong together", _m24_person),
              (25, "find trending streamers and follow them", _m25_rising),
              (26, "recordings interrupted by an update start again", _m26_resume),
              (27, "post only in the channel's recommended times", _m27_post_times),
              (28, "gambling is never posted", _m28_gambling),
              (29, "clips wrongly taken for gambling are checked again", _m29_gambling_look),
              (30, "good clips are kept when their text is wrong", _m30_keep_good_clips),
              (31, "every clip gets an engaging hook", _m31_hook_spare),
              (32, "newest streams first, old waiting clips deleted", _m32_newest_first),
              (33, "standout live moments are posted straight away", _m33_instant),
              (34, "curse words are starred out", _m34_censor),
              (35, "posted clips leave the Mac straight away", _m35_posted_now),
              (36, "every post follows the community guidelines", _m36_guidelines),
              (37, "one number for how many videos are posted a day", _m37_one_daily_number),
              (38, "tag the creator where a campaign asks for it", _m38_campaign_tags),
              (39, "no clip under 75 is posted or kept", _m39_lowest_rating),
              (40, "campaigns that only want videos about one subject", _m40_only_titles),
              (41, "campaign clips first, at 78 or more; other clips at 85 or more", _m41_campaigns_first),
              (42, "clips over TikTok's daily limit are sent again", _m42_tiktok_day_full),
              (44, "a removed creator's clips don't go to the next one added", _m44_removed_creators)]     # 43 is PR 105


def migrate():
    db.x("CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY, name TEXT, applied REAL)")
    done = {r["version"] for r in db.q("SELECT version FROM schema_version")}
    for version, name, fn in MIGRATIONS:
        if version in done:
            continue
        with db._lock:
            fn()
            db.x("INSERT INTO schema_version(version, name, applied) VALUES(?,?,?)", (version, name, time.time()))


def current():
    r = db.q("SELECT MAX(version) AS v FROM schema_version", one=True)
    return (r or {}).get("v") or 0
