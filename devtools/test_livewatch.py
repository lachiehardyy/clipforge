#!/usr/bin/env python3
"""Watching a creator live, end to end, against the fake-stream rig (make_rig.py) instead of Kick.

A pretend creator "goes live": the rig recording is played into the watcher at real speed, from 100 s to 300 s, in two
parts (the first feed drops at 200 s and the watcher has to reopen it, as happens when a Kick stream address expires).
A pretend chat sends about one message a second, and floods with "KEKW" just after the clutch moment at 255 s.

Checked: the rolling buffer never grows past its limit, flagged moments are cut (~90 s) and judged by the normal clip
finder, a clip reaches the Review Queue, the buffer is deleted afterwards, turned-down cuts leave nothing behind,
and the replay afterwards is either skipped (watched live) or only fills in what was missed.

Speech-to-text is replaced by the rig's known words (Whisper can't be downloaded in the sandbox).
Usage: test_livewatch.py [RIGDIR]     (takes about 4-5 minutes)
"""
import json
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
RIG = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rig/r10")
DATA = Path(tempfile.mkdtemp(prefix="cf-watch-"))
os.environ.update(CLIPFORGE_DATA=str(DATA), CLIPFORGE_NO_MONITOR="1", NO_BROWSER="1")

import engine  # noqa: E402

truth = json.loads((RIG / "truth.json").read_text())
FEEDS = [(100.0, 100.0), (200.0, 100.0)]          # (rig start, seconds) of each feed the watcher opens
CUT_BASE = {}                                      # cut file -> rig time of its first second
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def rig_words(a, b, base):
    return [{**w, "s": round(w["s"] - base, 2), "e": round(w["e"] - base, 2)} for w in truth["words"]
            if a - 0.01 <= w["s"] and w["e"] <= b + 0.01]


CURRENT = {"base": None}


def fake_transcribe(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None, english=False, hints=""):
    """For the clipper's cut projects: offset is in cut time; the cut started at CURRENT["base"] in the rig."""
    n = engine._wav_seconds(wav)
    base = CURRENT["base"] or 0.0
    return rig_words(base + offset, base + offset + n, base), "en"


engine.transcribe = fake_transcribe
import app  # noqa: E402,F401  (database, workers)
import chat  # noqa: E402
import db  # noqa: E402
import live  # noqa: E402
import livewatch  # noqa: E402
import monitor  # noqa: E402
import pipeline  # noqa: E402

live.SEG = 15
calls = {"n": 0}


def fake_resolve(url, max_height=1080):
    i = calls["n"]
    calls["n"] += 1
    if i >= len(FEEDS):
        return None                                # the stream has ended
    a, n = FEEDS[i]
    return ["-re", "-ss", str(a), "-t", str(n), "-i", str(RIG / "full.mp4")], {"title": "rig stream", "started": None}


livewatch.resolve_live = fake_resolve


def rig_of(sess, t):
    """Session time -> rig time (each feed starts at its own offset)."""
    run = max(r for r, off in sess.offsets.items() if off <= t + 0.01)
    return FEEDS[run][0] + (t - sess.offsets[run])


def piece_words(self, wav, t0, end):
    a = rig_of(self, t0)
    return rig_words(a, a + (end - t0), a - t0)


livewatch.Watch.transcribe_piece = piece_words
_orig_make = livewatch.Watch.make_clip


def make_clip(self, peak, cand, force=False):
    got = _orig_make(self, peak, cand, force)
    if got:
        p = db.get_project(got[0])
        CUT_BASE[got[0]] = rig_of(self, json.loads(p["options"])["live_t0"])
        print(f"  watcher flagged session {peak:.0f}s (rig {rig_of(self, peak):.0f}s), score {cand['total']}, "
              f"chat {cand.get('chat')}, sent as project {got[0]}", flush=True)
    return got


livewatch.Watch.make_clip = make_clip
_orig_run = pipeline.run_project


def run_project(pid):
    for _ in range(50):              # the watcher records where the cut starts just after handing it over
        if pid in CUT_BASE:
            break
        time.sleep(0.1)
    CURRENT["base"] = CUT_BASE.get(pid)
    return _orig_run(pid)


pipeline.run_project = run_project


class FakeChat(chat.ChatCounter):
    pass


SESS = {}


def fake_follow(platform, handle):
    c = FakeChat("test")
    c.state = "live"

    def talk():
        rnd = random.Random(3)
        while not c.stop_flag.is_set():
            s = SESS.get("s")
            if s and s.offsets:
                t = time.time() - s.wall0
                rig = rig_of(s, t) if t >= 0 else 0
                burst = 258 <= rig <= 268
                for _ in range(10 if burst else (1 if rnd.random() < 0.9 else 0)):
                    c.add("KEKW CLIP IT 💀" if burst else rnd.choice(["hi", "what game is this", "nice", "gg", "lol"]))
            time.sleep(1)
    threading.Thread(target=talk, daemon=True).start()
    return c


chat.follow = fake_follow

uid = db.create_user("watcher", "pw12345678")
cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, auto, created) VALUES(?,?,?,?,?,?,?,?)",
           (uid, "Rig Streamer", "kick", "rigstreamer", "https://kick.com/rigstreamer", "active", 1, time.time()))
creator = db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)
t_start = time.time()
sid = livewatch.start(creator, db.get_settings(uid))
SESS["s"] = live._sessions[sid]
w = SESS["s"]
most = 0
while live.running(sid) and time.time() - t_start < 400:
    most = max(most, len(list(w.dir.glob("seg_*.ts"))))
    time.sleep(1)
check("not restarted once the stream is over", livewatch.ensure(creator, force=True) is None)
row = db.q("SELECT * FROM live_sessions WHERE id=?", (sid,), one=True)
print("session:", row["state"], "|", row["message"])
check("feed reopened after it dropped", w.reopens == 1, f"reopens={w.reopens}")
check("rolling buffer stayed small", most <= w.keep + 2, f"most pieces on disk {most}, limit {w.keep} x {live.SEG}s")
check("buffer deleted after the stream", not w.dir.exists())
check("moments were sent to the clipper", len(w.cuts) >= 1, f"{len(w.cuts)} cuts")
deadline = time.time() + 300
while time.time() < deadline:
    busy = db.q("SELECT COUNT(*) AS n FROM projects WHERE live_session=? AND status NOT IN ('done','error')", (sid,), one=True)["n"]
    clips = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.live_session=?", (sid,))
    if not busy and all(c["status"] in ("ready", "error") for c in clips):
        break
    time.sleep(2)
projs = db.q("SELECT * FROM projects WHERE live_session=?", (sid,))
for p in projs:
    print(f"  project {p['id']}: {p['status']} | {p['message']} | {p['error'] or ''} | {p['title']}")
clips = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.live_session=?", (sid,))
for c in clips:
    base = CUT_BASE.get(c["project_id"], 0)
    print(f"  clip {c['id']}: {c['status']} {c['t1'] - c['t0']:.1f}s at rig {base + c['t0']:.0f}-{base + c['t1']:.0f}s "
          f"score={c['score']} {c['error'] or ''}")
check("at least one live clip made and rendered", clips and all(c["status"] == "ready" for c in clips), f"{len(clips)} clips")
check("no more than 3 clips for the stream", len(clips) <= 3)
check("every clip is at least 20 s", all(c["t1"] - c["t0"] >= 20 - 0.05 for c in clips))
moments = [m for m in truth["moments"] if 100 <= m["start"] <= 290]
hits = [c for c in clips if any(CUT_BASE.get(c["project_id"], 0) + c["t0"] - 15 <= m["start"] <= CUT_BASE.get(c["project_id"], 0) + c["t1"]
                                for m in moments)]
check("live clips land on real moments", clips and len(hits) == len(clips), f"{len(hits)}/{len(clips)}")
chat_lift = [json.loads(p["options"]).get("live_chat") for p in projs]
check("chat flood was noticed", any(c and c["ratio"] >= 3 for c in chat_lift), str(chat_lift))
cuts = list((DATA / "live" / "cuts").glob("*.mp4"))
livewatch.tidy_cuts(DATA)
left = db.q("SELECT p.id FROM projects p WHERE live_session=? AND NOT EXISTS (SELECT 1 FROM clips c WHERE c.project_id=p.id)", (sid,))
check("turned-down moments leave nothing behind", not left and len(list((DATA / "live" / "cuts").glob("*.mp4"))) <= len(clips),
      f"{len(left)} empty projects, {len(cuts)} cuts before tidy")

# ---- the replay afterwards
row = db.q("SELECT * FROM live_sessions WHERE id=?", (sid,), one=True)
st0 = row["created"] - 100            # the stream started 100 s before we began watching (rig time 0)
st = db.get_settings(uid)
plan = livewatch.replay_plan({"creator_id": cid, "started": st0, "duration": 600}, st)
print("replay plan (watched 200 of 600 s):", plan)
check("partly watched replay only fills in", plan and not plan["skip"] and plan["cap_left"] == 3 - len(clips))
if clips:
    c = clips[0]
    rt = CUT_BASE[c["project_id"]] + c["t0"]
    check("live clip's stretch is excluded from the replay", any(a <= rt <= b for a, b in plan["skip_ranges"]),
          f"clip at rig {rt:.0f}s, ranges {plan['skip_ranges']}")
sid2 = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, state, status, found) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (uid, cid, "kick", "abc", "https://kick.com/rigstreamer/videos/abc", "rig stream",
                                             row["created"] - 20, 230, "replay", "found", time.time()))
pid = monitor.queue_stream(sid2)
s2 = db.q("SELECT * FROM streams WHERE id=?", (sid2,), one=True)
check("fully watched replay isn't clipped again", pid is None and s2["status"] == "live_done", s2["status"])
print("took", round(time.time() - t_start), "s")
print("ALL PASS" if ok else "SOME FAILED")
os._exit(0 if ok else 1)
