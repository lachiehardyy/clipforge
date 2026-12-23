"""Two posts that went up with wrong words (22 December 2026), corrected and made again.

  * Speed in Japan: the video's own captions had left out "So, Jamal, how do you feel about being in Japan right now?" and
    ran seconds late, so the hook was about "Japan" asking for something and Jamal wasn't mentioned.
  * Lacy and Clix playing chess: "Why would you give me the knight?" was written "the night", and Lacy was called "her".

Each is found by its YouTube address, so this does nothing in a ClipForge that didn't post them. The corrected clip is
rendered straight away and takes the old post's place once the old post has been deleted on YouTube (postplan.redo).
It runs once per clip: afterwards the clip has a repost in the plan. (Signing in to Claude then rewrote both hooks once
more, because the hook refresh didn't skip corrected clips. "rewritten" is that line: a repost still waiting with it gets
its corrected hook back.)

On 23 December a Jason clip went up with a slur in its hook and title. Lachie deleted it on YouTube and on TikTok and asked
for it again with other words. "everywhere": it goes to TikTok again too, and is submitted to its campaign again.
"""
import json
import time
import traceback

import db

# old posts Lachie has said they deleted (22 December 2026; the public page is gone too). ClipForge's own check kept
# answering that this one still exists, so it isn't asked again (postplan._redo_blocker).
DELETED = ("dde4hW4FVd8", "8KJHUgCFSgI")

ON_HOLD = 5 * 86400

FIXES = [
    {"video": "dde4hW4FVd8",
     "rewritten": "Speed's Stream Went From Thief To Autographs 💀",
     "hook": "Jamal Got Asked About Japan And Said This 😭",
     "caption": "Jamal got asked how Japan is going 😭",
     "post_title": "Jamal On What Japan Is Really Like With Speed 😭",
     "summary": "Jamal is asked how it feels to be in Japan, then a fan wants a shirt signed by Speed.",
     "people": ["Speed", "Jamal"],
     "words": [
        ("Why", 1741.7, 1741.9), ("would", 1741.9, 1742.04), ("you", 1742.04, 1742.12), ("just", 1742.1, 1742.24),
        ("call", 1742.24, 1742.4), ("me", 1742.4, 1742.52), ("a", 1742.52, 1742.66), ("thief?", 1742.66, 1742.92),
        ("So,", 1744.82, 1745.14), ("Jamal,", 1745.2, 1745.38), ("how", 1745.42, 1745.5), ("do", 1745.5, 1745.58),
        ("you", 1745.58, 1745.66), ("feel", 1745.66, 1745.82), ("about", 1745.82, 1746.0),
        ("being", 1746.0, 1746.18), ("in", 1746.18, 1746.28), ("Japan", 1746.28, 1746.52),
        ("right", 1746.52, 1746.72), ("now?", 1746.72, 1746.88), ("You", 1747.1, 1747.42),
        ("already", 1747.71, 1747.95), ("know.", 1747.95, 1748.6), ("You", 1749.09, 1749.31),
        ("already", 1749.31, 1749.47), ("know,", 1749.47, 1749.65), ("man.", 1749.73, 1749.81),
        ("Love", 1749.93, 1750.01), ("it.", 1749.93, 1750.03), ("man.", 1750.05, 1750.17),
        ("Love", 1750.47, 1750.73), ("it.", 1750.73, 1750.91), ("It's", 1751.09, 1751.27),
        ("amazing.", 1751.27, 1751.53), ("It", 1751.62, 1752.02), ("is", 1752.02, 1752.24),
        ("amazing,", 1752.24, 1752.6), ("bro.", 1752.6, 1752.78), ("Japan", 1753.89, 1754.49),
        ("is", 1754.49, 1754.83), ("amazing,", 1754.83, 1755.23), ("dawg.", 1755.23, 1755.45),
        ("Beautiful.", 1756.4, 1757.0), ("Speed", 1763.62, 1764.08), ("sign,", 1764.08, 1764.46),
        ("please.", 1764.46, 1764.76), ("Wait", 1765.79, 1766.19), ("hold", 1766.19, 1766.35),
        ("it.", 1766.35, 1766.49), ("You", 1766.65, 1766.79), ("gotta", 1766.79, 1766.93),
        ("hold", 1766.93, 1767.15), ("it,", 1767.15, 1767.27), ("bro.", 1767.27, 1767.41), ("You", 1768.68, 1768.76),
        ("gotta", 1768.68, 1768.82), ("hold", 1768.82, 1769.06), ("it.", 1769.06, 1769.76),
        ("Spread", 1772.05, 1772.49), ("it", 1772.49, 1772.69), ("out.", 1772.69, 1772.83),
        ("Yeah.", 1772.95, 1773.1), ("Oh", 1775.5, 1775.7), ("my", 1775.7, 1775.9), ("gosh.", 1775.9, 1776.3),
        ("There", 1776.95, 1777.2), ("you", 1777.2, 1777.3), ("go.", 1777.3, 1777.5), ("There", 1778.4, 1778.65),
        ("you", 1778.65, 1778.8), ("go.", 1778.8, 1779.0)]},
    {"video": "H3UcCmMBgEc",
     "rewritten": "Skydive's One Move Had Lacy's Stream HEATED 😭",
     "hook": "Why Would Clix Give Lacy The Knight? 👀",
     "caption": "Why would Clix give Lacy the knight? 👀",
     "post_title": "Lacy Questioned Clix Giving Him The Knight 😭",
     "summary": "Lacy can't believe Clix gave up a knight in their chess game.",
     "people": ["Lacy", "Clix"],
     "swap": {"night": "knight"}},
    {"video": "8KJHUgCFSgI",
     "everywhere": True,
     "hook": "Jason Can't Fake A Laugh At Your Links 😭",
     "caption": "Jason said he can't fake a laugh when your link isn't funny 😭",
     "post_title": "Jason Got Honest About The Links People Send Him 😭",
     "summary": "Jason says he can't fake a laugh when people send him links that aren't funny, so he skips them.",
     "people": ["Jason"],
     "swap": {}},
]


def _clip_of(video):
    return db.q("SELECT c.*, p.user_id AS uid FROM publishes b JOIN clips c ON c.id=b.clip_id JOIN projects p ON "
                "p.id=c.project_id WHERE b.platform='youtube' AND b.status='done' AND b.url LIKE ? LIMIT 1",
                (f"%{video}%",), one=True)


def _swap(w, swap):
    """"night." -> "knight." """
    t = str(w["w"])
    core = t.strip(".,!?\"'").lower()
    return {**w, "w": t.lower().replace(core, swap[core])} if core in swap else w


def _right_words(c, fix):
    """Puts the right words into the stream's transcript, for this clip only. -> the clip's words, or None"""
    import pipeline
    import proofread
    f = pipeline.project_dir(c["project_id"]) / "transcript.json"
    allw = json.loads(f.read_text()) if f.exists() else []
    a, b = c["t0"] - 0.05, c["t1"] + 0.1
    if fix.get("words"):
        new = proofread.splice(allw, [{"w": w, "s": s, "e": e} for w, s, e in fix["words"]], a, b)
    else:
        new = [_swap(w, fix["swap"]) if a <= w["s"] <= b else w for w in allw]
    mine = [w for w in new if w["s"] >= a and w["e"] <= b]
    if not mine:
        return None
    f.write_text(json.dumps(new))
    return " ".join(str(w["w"]) for w in mine)


def _fix(c, fix):
    import pipeline
    import postplan
    import publishing
    uid = c["uid"]
    if c["status"] in ("queued", "rendering") or c.get("uncensored") == 1 or publishing.mode(db.get_settings(uid)) == "full_manual" \
            or not db.get_connection(uid, "youtube"):
        return False             # not now: tried again in a minute
    text = _right_words(c, fix)
    if not text:
        return False
    cap = json.loads(c.get("cap") or "null") or {}
    cap.update(main=fix["caption"], alts=[], options=[], title=fix["hook"], post_title=fix["post_title"],
               summary=fix["summary"], people=fix["people"], read=pipeline.WORDS_READ)
    cards = json.loads(c.get("cards") or "[]") or [{"start": 0.3, "end": 4.0}]
    cards[0] = {**cards[0], "text": fix["hook"]}
    # mine: the hook was written for this clip, so nothing rewrites it; auto_keep: not deleted after 2 hours
    db.update("clips", c["id"], transcript=text, title=fix["hook"], cap=json.dumps(cap), cards=json.dumps(cards),
              autocheck=None, mine=1, auto_keep=1)
    again = bool(postplan.redo(uid, [c["id"]])["redo"])
    if again and fix.get("everywhere"):
        # the old TikTok post and the old submission are of a post that's gone: neither may hold back the new one
        db.x("UPDATE publishes SET status='removed', message='You deleted this post on TikTok.' WHERE clip_id=? AND platform='tiktok'",
             (c["id"],))
        db.x("UPDATE submissions SET clip_id=NULL WHERE clip_id=?", (c["id"],))
        # Lachie is asked about its sound first (the word can still be heard): it waits until it's given a time
        db.x("UPDATE scheduled_posts SET at=? WHERE clip_id=? AND status='waiting'", (time.time() + ON_HOLD, c["id"]))
    return again


def _to_do(c, fix):
    r = db.q("SELECT status FROM scheduled_posts WHERE clip_id=? AND replaces_url IS NOT NULL ORDER BY id DESC LIMIT 1",
             (c["id"],), one=True)
    return not r or (r["status"] == "waiting" and c["title"] == fix.get("rewritten"))


def sweep():
    """Called every minute by the monitor, before anything is tidied away. -> clip ids being made again"""
    done = []
    for fix in FIXES:
        try:
            c = _clip_of(fix["video"])
            if c and _to_do(c, fix) and _fix(c, fix):
                done.append(c["id"])
        except Exception:
            traceback.print_exc()
    return done
