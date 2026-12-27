"""Keeps every post within the community guidelines of YouTube, TikTok and Instagram, whichever way it is posted.

Lachie, 2026-12-23, after TikTok stopped @vyralix09 from posting for days: "ensure all posts from now on follow the
community guidelines of both YouTube and TikTok". On 2026-12-27 Lachie added Instagram, and asked for TikTok's current terms.
The rules this follows (YouTube read 23 December 2026, the others 27 December 2026):
  YouTube  hate speech answer/2801939, harassment answer/2802268, vulgar language answer/10072685, sexual content
           answer/2802002, violence answer/2802008, dangerous acts answer/2801964, hashtags answer/6390658,
           paid promotion answer/154235 (all on support.google.com/youtube)
  TikTok   Community Guidelines in force since 24 September 2026 (tiktok.com/community-guidelines), and its Terms of Service
  Instagram  Meta's Community Standards (transparency.meta.com/policies/community-standards: hateful conduct, bullying and
           harassment, violent and graphic content, nudity, restricted goods, coordinating harm), Instagram's Terms of Use, and
           its original content guidelines (creators.instagram.com/original-content-guidelines)

Where each part is dealt with:
  * curse words and slurs in the text, hashtags and on the video: starred out (censor.py)
  * slurs said out loud, and heavy swearing: the sound is cut for those words when a clip is rendered (censor.mute)
  * gambling: gambling.py, asked from here, so every way of posting only has to ask this file
  * paid clips: labelled as paid (publish.youtube_upload, bufferpost.create_post). By hand, "Post by hand" says how
  * at most 5 hashtags on TikTok and on Instagram: bufferpost.fit_caption, handpost.caption_for
  * everything else (hate, threats, sexual content, self-harm, dangerous acts, drugs, private details): the words below, and
    the AI reads the transcript, what's on screen and the text of the post (look()).
What no check of one clip can settle: TikTok and Instagram show clips of someone else's video to fewer people when little was
added to them ("unoriginal content"). That limits reach, it isn't a ban.

Automatic posts wait until the AI has read the clip. publishing.start asks refusal() for every upload.
"""
import hashlib
import json
import re
import threading
import time
import traceback

import db
import gambling

V = 2                     # bump when look() changes, so old answers are done again
RETRY = 1800              # the AI didn't answer: try again after this

# against the rules of every site however it is meant
WORDS = re.compile(r"\b(kill (?:yourself|yourselves|urself)|kys|(?:go )?hang yourself|neck yourself|"
                   r"heil hitler|white power|gas the jews|child porn\w*)\b", re.I)

RULES = {                 # rule: (what the AI is asked, what the clip does when the answer is yes)
    "hate": ("Does anyone insult or attack people because of their race, religion, nationality, gender or sexuality?",
             "insults or attacks people because of their race, religion, nationality, gender or sexuality"),
    "threat": ("Does anyone seriously threaten a real person, or praise real violence?",
               "seriously threatens a real person, or praises real violence"),
    "minor": ("Does anyone call someone under 18 sexy, or talk sexually about them?",
              "calls someone under 18 sexy, or talks sexually about them"),
    "sexual": ("Does anyone describe sex in detail, or show nudity?", "describes sex in detail, or shows nudity"),
    "self_harm": ("Does anyone encourage suicide or self-harm?", "encourages suicide or self-harm"),
    "dangerous": ("Does anyone do a dangerous stunt, a dangerous challenge or a crime in real life, or explain how to do one?",
                  "shows or explains a dangerous stunt, a dangerous challenge or a crime in real life"),
    "drugs": ("Does anyone take, sell or promote real illegal drugs?", "shows or promotes real illegal drugs"),
    "goods": ("Does anyone sell or advertise vapes, tobacco, alcohol or weapons?", "sells or advertises something from this list: vapes, tobacco, alcohol, weapons"),
    "bully": ("Does anyone wish death or a disease on a real person, or humiliate someone with sexual insults?",
              "wishes death or a disease on a real person, or humiliates someone with sexual insults"),
    "extremist": ("Does anyone praise or support a terrorist or hate group?", "praises or supports a terrorist or hate group"),
    "private": ("Does anyone give away a real person's address or phone number?", "gives away a real person's address or phone number"),
    "injury": ("Does the streamer see or talk about someone being badly injured, bleeding or dead in a real accident or fight?", "shows someone badly hurt or killed in real life"),
}

NO_JOKES = ("sexual", "self_harm", "private", "goods")      # not allowed as a joke either


# the small AI finds sexual talk about a minor, but then talks itself out of it when asked again. So a yes there is confirmed by
# an age or a word for one in what's said, instead of by a second question
UNDER_18 = re.compile(r"\b(1[0-7]|ten|eleven|twelve|(?:thir|four|fif|six|seven)teen|under ?(?:age|18|eighteen)|minors?|kids?|child(?:ren)?|"
                      r"(?:high|middle) ?school\w*|jailbait|little (?:girl|boy)s?)\b", re.I)


# ---------------------------------------------------------------- what is known already

def _cap(c):
    try:
        return json.loads(c.get("cap") or "null") or {}
    except ValueError:
        return {}


def _post_text(c):
    cap = _cap(c)
    return " / ".join(dict.fromkeys(str(x) for x in (cap.get("title") or c.get("title"), cap.get("post_title"), cap.get("main")) if x))


def _key(c):
    """What the AI read: a new hook, caption or cut is read again."""
    return hashlib.sha1(json.dumps([c.get("transcript"), _post_text(c)]).encode()).hexdigest()[:16]


def seen(c):
    """The AI's answer about this clip as it is now, or None if it hasn't read it."""
    try:
        k = json.loads(c.get("guidelines") or "null")
    except ValueError:
        return None
    return k if k and k.get("v") == V and k.get("for") == _key(c) else None


def _own(c):
    m = WORDS.search((c.get("transcript") or "") + " . " + _post_text(c) + " . " + " ".join(_cap(c).get("tags") or []))
    if m:
        return f"\"{m.group(0)}\" is in the clip or its caption"
    k = seen(c)
    return f"it {RULES[k['rule']][1]}" if k and k.get("rule") in RULES else None


def reason(c, proj=None):
    """Why this clip is never posted, as a full sentence, or None."""
    if not c:
        return None
    w = gambling.why(c, proj)
    if w:
        return f"Gambling: {w}. ClipForge never posts gambling."
    w = _own(c)
    return f"Against the community guidelines of YouTube, TikTok and Instagram: {w}." if w else None


def refusal(c):
    """What you're told when an upload is refused, or None."""
    no = gambling.refusal(c)
    if no or not c:
        return no
    w = _own(c)
    if w:
        return f"Not posted: this clip is against the community guidelines of YouTube, TikTok and Instagram ({w})."
    if c.get("uncensored"):
        import pipeline
        if pipeline.says_slur(c):
            return "Not posted: a slur or heavy swearing can still be heard in this video. Re-render the clip and it is muted."
    return None


# ---------------------------------------------------------------- the AI reads it

def _prompt(c, screen=""):
    """One yes/no question per rule. Asked "which rule does this break, or none?", the small AI answered "none" to 11 of
    12 clear violations; asked like this it caught 11 of the 12."""
    return ("A clip from a livestream. The streamer is often playing a video game: whatever happens inside a game (killing, "
            "stealing, guns, bombs) isn't real life.\n"
            f"Transcript: {(c.get('transcript') or '')[:3000]}\n"
            + (f"On screen: {screen[:700]}\n" if screen else "") +
            f"Title: {_post_text(c)[:400]}\n\n"
            "Answer each question about this clip with true or false:\n"
            + "\n".join(f'- "{k}": {q}' for k, (q, _) in RULES.items()) +
            "\nReply as JSON with exactly these keys: {" + ", ".join(f'"{k}": false' for k in RULES) + "}")


def _sure_prompt(c, rule):
    return (f"Transcript of a clip from a livestream: {(c.get('transcript') or '')[:3000]}\n"
            f"Title and caption: {_post_text(c)[:400]}\n\n"
            f"Someone reported it, because the clip {RULES[rule][1]}.\n"
            "Is that report right? It is wrong when it's about a video game, " + ("" if rule in NO_JOKES else "a joke or teasing "
            "between friends, ordinary swearing, ") + 'or only a mention. Reply as JSON: {"why": "one short sentence", "right": true or false}')


def _yes(v):
    return v is True or str(v).strip().lower() in ("true", "yes")


def _sure(c, rule, ask):
    if rule == "minor":
        return bool(UNDER_18.search((c.get("transcript") or "") + " . " + _post_text(c)))
    return _yes((ask(_sure_prompt(c, rule)) or {}).get("right"))


def judge(c, ask, screen=""):
    """-> the name of the rule the clip breaks, or None. A yes counts only when it's confirmed (_sure), because a clip is
    deleted over it."""
    r = ask(_prompt(c, screen))
    if not isinstance(r, dict) or not any(k in r for k in RULES):
        raise RuntimeError("the AI didn't answer the questions")
    return next((k for k in RULES if _yes(r.get(k)) and _sure(c, k, ask)), None)


def look(c, st=None, ask=None):
    """The AI reads the clip and its answer is remembered. `ask` replaces the AI in tests."""
    import localai
    res = {"v": V, "for": _key(c), "at": time.time(), "ok": False, "rule": None}
    if ask is None:
        host, model = localai.pick(st if st is not None else db.get_settings(gambling._owner(c)), "writer")
        if host and model:
            ask = lambda p: localai.ask(host, model, p, temperature=0.0, max_tokens=160, timeout=localai.WRITER_TIMEOUT)
    try:
        if ask:
            screen = str((json.loads(c.get("autocheck") or "null") or {}).get("screen") or "")
            res["rule"] = judge(c, ask, screen)
            res["ok"] = res["rule"] is None
    except Exception:
        traceback.print_exc()           # busy or stopped: read again later
    db.update("clips", c["id"], guidelines=json.dumps(res))
    return res


def state(c, st):
    """For anything that posts by itself: ("block", why), ("wait", why) or ("ok", ""). Includes gambling."""
    import localai
    s = gambling.state(c, st)
    if s[0] == "block":
        return s
    w = _own(c)
    if w:
        return "block", w
    if s[0] == "wait":
        return s
    if (seen(c) or {}).get("ok") or not all(localai.pick(st, "writer")):
        return "ok", ""
    return "wait", "Checking it against the community guidelines"


def may_post(c, st, now=None):
    """state() == ok. What still has to be checked starts in the background, one clip at a time."""
    if gambling.state(c, st)[0] != "ok":
        return gambling.may_post(c, st, now)
    s = state(c, st)[0]
    if s == "wait":
        k = seen(c)
        if (not k or (now or time.time()) - k["at"] >= RETRY) and not gambling._busy.is_set():
            gambling._busy.set()
            threading.Thread(target=_look_bg, args=(c["id"], st), daemon=True, name="guidelines-look").start()
    return s == "ok"


def _look_bg(cid, st):
    try:
        c = db.get_clip(cid)
        if c:
            look(c, st)
    except Exception:
        traceback.print_exc()
    finally:
        gambling._busy.clear()
        import instant
        instant.soon(cid)
