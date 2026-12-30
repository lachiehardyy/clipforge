"""Claude submits your freshly posted clips on Content Rewards for you.

Content Rewards only accepts a clip for 30 minutes after it's posted and has no submit API, so ClipForge hands each
newly posted Content Rewards clip to your Claude scheduled task (its API trigger, set up on the Publishing page).
Claude then submits it in your own signed-in Chrome and leaves a note that marks it submitted here (inbox_sweep). ClipForge itself never opens or
fills in the campaign site, and the token is only ever sent to api.anthropic.com.
"""
import json
import re
import time

import campaigns
import db


AUTO_WINDOW = 25 * 60            # Content Rewards only takes a clip for 30 minutes after it's posted
FIRE_PREFIX = "https://api.anthropic.com/v1/claude_code/"


def is_content_rewards(url):
    return bool(re.match(r"https?://([a-z0-9-]+\.)*contentrewards\.com(/|$)", (url or "").strip(), re.I))


def fire_ready(st):
    """The scheduled task's address and token are set, look right, and the switch isn't off."""
    url = (st.get("cr_fire_url") or "").strip()
    return bool(url.startswith(FIRE_PREFIX) and url.rstrip("/").endswith("/fire") and (st.get("cr_fire_token") or "").strip()
                and st.get("cr_auto_submit") != "off")


def fire(st, text, timeout=20):
    """POST to the user's Claude scheduled task (API trigger). Returns (ok, message). The token only ever goes to
    api.anthropic.com."""
    import requests
    url = (st.get("cr_fire_url") or "").strip()
    if not url.startswith(FIRE_PREFIX):
        return False, "The address should start with " + FIRE_PREFIX
    try:
        r = requests.post(url, json={"text": text[:60000]}, timeout=timeout,
                          headers={"Authorization": "Bearer " + (st.get("cr_fire_token") or "").strip(),
                                   "anthropic-version": "2026-10-21", "Content-Type": "application/json"})
    except Exception as e:
        return False, f"Couldn't reach Claude: {e.__class__.__name__}"
    if r.status_code >= 300:
        return False, f"Claude said no ({r.status_code}): {r.text[:200]}"
    return True, "Claude got it"


def submit_request_text(r, page, now):
    left = max(0, int(((r["posted_at"] or now) + 30 * 60 - now) // 60))
    return ("ClipForge: a campaign clip was just posted. Submit it on Content Rewards in Lachie's Chrome now "
            f"(about {left} minutes left of the 30-minute window).\n"
            + json.dumps({"submission_id": r["id"], "campaign": r["cname"], "submit_page": page, "post_url": r["post_url"],
                          "platform": r["platform"], "clip_id": r["clip_id"], "posted_at": r["posted_at"]}, ensure_ascii=False)
            + "\nIn Chrome use only contentrewards.com, in a tab you open yourself. Don't open ClipForge or any other "
              "tab or site.")


_inflight = set()    # submissions being handed over right now, so a slow send is never sent twice


def _hand_over(sid, st, text, send):
    """Send one submission to Claude, and mark it asked only once Claude has it. If the app closes mid-send (every
    update restarts it) or Claude can't be reached, it isn't marked, so the next minute's sweep tries again while the
    window is still open."""
    try:
        if send:
            got = send(st, text)
            ok = got is not False and not (isinstance(got, tuple) and not got[0])
        else:
            ok = fire(st, text)[0]
        if ok:
            db.update("submissions", sid, auto_asked=time.time())
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        _inflight.discard(sid)


def auto_submit_sweep(now=None, send=None):
    """Called every minute by the monitor. Each newly posted Content Rewards clip is handed to Claude once, while
    there's still time to submit it. A send that didn't get through is tried again the next minute, until it does
    or the window is too nearly over. Returns how many were handed over."""
    import threading
    now = now or time.time()
    n = 0
    rows = db.q("SELECT s.*, c.name AS cname, c.submit_url, c.url FROM submissions s JOIN campaigns c ON c.id=s.campaign_id "
                "WHERE s.status='posted' AND s.auto_asked IS NULL AND s.post_url IS NOT NULL AND s.posted_at>=?",
                (now - AUTO_WINDOW,))
    settings = {}
    for r in rows:
        if r["id"] in _inflight:
            continue
        page = campaigns.submit_page(r)
        if not is_content_rewards(page):
            continue
        st = settings.setdefault(r["user_id"], db.get_settings(r["user_id"]))
        if not fire_ready(st):
            continue
        _inflight.add(r["id"])
        text = submit_request_text(r, page, now)
        if send:
            _hand_over(r["id"], st, text, send)
        else:
            threading.Thread(target=_hand_over, args=(r["id"], st, text, None), daemon=True).start()
        n += 1
    return n


# --- Claude's "Clip submitted" notes ---------------------------------------------------------------------------------
# Claude can't open ClipForge (it may use only contentrewards.com in Chrome), so after Content Rewards shows "Clip
# submitted" it leaves a small note in this folder on the Mac. ClipForge reads the notes every minute, marks those
# submissions submitted and sends the "Submitted to Content Rewards" phone alert. A note only counts when its post link
# matches the submission's own post link, so a note can never mark the wrong clip.

def inbox_dir():
    import os
    from pathlib import Path
    data = Path(os.environ.get("CLIPFORGE_DATA") or Path(__file__).parent / "data")
    return Path(os.environ.get("CLIPFORGE_CR_INBOX") or data / "cr_submitted")


def _link_key(url):
    """The same post whatever way the link is written: youtube.com/shorts/X, youtu.be/X and watch?v=X all match, and
    so do TikTok links with or without www or a query string."""
    u = (url or "").strip()
    m = re.search(r"(?:youtube\.com/(?:shorts/|watch\?(?:.*&)?v=|live/)|youtu\.be/)([A-Za-z0-9_-]{6,})", u)
    if m:
        return "yt:" + m.group(1)
    m = re.search(r"tiktok\.com/@([^/?#]+)/video/(\d+)", u, re.I)
    if m:
        return "tt:" + m.group(2)
    return re.sub(r"^https?://(www\.)?|[?#].*$|/+$", "", u.lower())


def inbox_sweep(now=None):
    """Read Claude's notes (one JSON file each: {"submission_id": N, "post_url": "..."}). Returns how many submissions
    were marked submitted. Notes that don't match a submission go to the "not matched" folder, untouched."""
    import alerts
    now = now or time.time()
    box = inbox_dir()
    if not box.is_dir():
        return 0
    n = 0
    for f in sorted(box.glob("*.json")):
        try:
            note = json.loads(f.read_text(encoding="utf-8"))
            sid = int(note["submission_id"])
            link = str(note.get("post_url") or "")
        except Exception:
            note, sid, link = None, None, ""
        r = db.q("SELECT * FROM submissions WHERE id=?", (sid,), one=True) if sid else None
        if not r or not link or _link_key(link) != _link_key(r.get("post_url")):
            bad = box / "not matched"
            bad.mkdir(exist_ok=True)
            f.replace(bad / f.name)
            continue
        if r["status"] in ("planned", "posted"):
            db.update("submissions", sid, status="submitted", submitted_at=now,
                      note=((r.get("note") or "") + " Submitted by Claude.").strip()[:300])
            try:
                alerts.submitted(sid)
            except Exception:
                pass
            n += 1
        f.unlink()
    return n
