"""Claude submits your freshly posted clips on Content Rewards for you.

Content Rewards only accepts a clip for 30 minutes after it's posted and has no submit API, so ClipForge hands each
newly posted Content Rewards clip to your Claude scheduled task (its API trigger, set up on the Publishing page).
Claude then submits it in your own signed-in Chrome and marks it submitted here. ClipForge itself never opens or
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
            + "\nWhen it's submitted, mark it in ClipForge: PATCH http://localhost:8765/api/submissions/"
            f"{r['id']} with {{\"status\": \"submitted\"}}.")


def auto_submit_sweep(now=None, send=None):
    """Called every minute by the monitor. Each newly posted Content Rewards clip is handed to Claude once, while
    there's still time to submit it. Returns how many were handed over."""
    import threading
    now = now or time.time()
    send = send or (lambda st, text: threading.Thread(target=fire, args=(st, text), daemon=True).start())
    n = 0
    rows = db.q("SELECT s.*, c.name AS cname, c.submit_url, c.url FROM submissions s JOIN campaigns c ON c.id=s.campaign_id "
                "WHERE s.status='posted' AND s.auto_asked IS NULL AND s.post_url IS NOT NULL AND s.posted_at>=?",
                (now - AUTO_WINDOW,))
    settings = {}
    for r in rows:
        page = campaigns.submit_page(r)
        if not is_content_rewards(page):
            continue
        st = settings.setdefault(r["user_id"], db.get_settings(r["user_id"]))
        if not fire_ready(st):
            continue
        db.update("submissions", r["id"], auto_asked=now)    # once only, even if Claude can't be reached
        send(st, submit_request_text(r, page, now))
        n += 1
    return n
