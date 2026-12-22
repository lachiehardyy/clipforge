"""Stage 2: deep analysis and candidate selection.

Only the shortlist from Stage 1 gets here. For each moment:
  * the surrounding footage is looked at properly (what came before, what comes after), with the better speech model,
  * the Conversation, Audio and Visual analysts each post what they found to the moment's shared case file,
  * the Viral Clip Selection agent reads all of it, picks the best start and end, and scores eight criteria out of 100.
Then everything is ranked together; repeats, overlaps, ineligible and weak moments are dropped, and only what clears the
quality bar goes on to production.

Nothing is analysed twice: moments whose surroundings overlap share one fetch and one transcription, and a window that
was already transcribed with the same model is read back from the cache.
"""
import hashlib
import json
import re
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import agents
import captions
import engine
import footage
import scoring

VERSION = 2


def _hms(t):
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def build_groups(rows, cfg, duration, max_len=420.0):
    """Moments whose surroundings overlap are analysed together (one fetch, one transcription). -> [{"w0","w1","rows"}]"""
    out = []
    for r in sorted(rows, key=lambda r: r["t0"]):
        buf = r["s1"].get("buffer") or {"before": 8, "after": 6}
        w0 = max(0.0, r["t0"] - buf["before"] - cfg["ctx_before"] - 18)
        w1 = min(duration, r["t1"] + buf["after"] + cfg["ctx_after"] + 12)
        if out and w0 <= out[-1]["w1"] + 10 and w1 - out[-1]["w0"] <= max_len:
            out[-1]["w1"] = max(out[-1]["w1"], w1)
            out[-1]["rows"].append(r)
        else:
            out.append({"w0": w0, "w1": w1, "rows": [r]})
    return out


def window_words(run, w0, w1):
    """The transcript and loudness for [w0, w1]. Reuses the scan's own words when the same model would give the same words;
    otherwise fetches just that window's audio and transcribes it with the better model (cached). -> (words, energy, how)"""
    cfg = run.cfg
    e = run.energy
    step = float(e["step"])
    i0 = max(0, int((w0 - float(e["t0"])) / step))
    i1 = min(len(e["db"]), int((w1 - float(e["t0"])) / step) + 1)
    sl = {"t0": float(e["t0"]) + i0 * step, "step": step, "db": e["db"][i0:i1]}
    if cfg["stage2_model"] == cfg["stage1_model"] or run.used_captions:
        return [w for w in run.words if w0 - 0.5 <= w["s"] <= w1 + 0.5], sl, "reused the scan's transcript"
    hints = run.hints(w0, w1)
    h = hashlib.sha1(f"{run.src.key}|{int(w0)}|{int(w1)}|{cfg['stage2_model']}|{hints}|v{VERSION}".encode()).hexdigest()[:24]
    cp = Path(run.data) / "cache" / "windows" / f"{h}.json"
    cp.parent.mkdir(parents=True, exist_ok=True)
    if cp.exists():
        try:
            d = json.loads(cp.read_text())
            return d["words"], d["energy"], "cached"
        except Exception:
            cp.unlink(missing_ok=True)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "w.wav"
        got = run.src.audio_wav(w0, w1, wav, kind="stage2_audio", cancel=run.cancelled)
        start = got.get("start", w0)
        energy = engine.audio_energy(wav, start)
        words = run.transcribe(wav, start, w1 - start, cfg["stage2_model"], hints)
    cp.write_text(json.dumps({"words": words, "energy": energy}))
    return words, energy, f"re-listened with the {cfg['stage2_model']} model"


def _vis_for(run, row, pad=3.0):
    """A small picture-bearing copy of just this moment, for the visual analyst. None if the source has none."""
    if not run.cfg["visual"] or not run.src.fmt("preview") or not row.get("look", True):
        return None
    try:
        path, off = footage.ensure(run.pid, row["t0"] - pad, row["t1"] + pad, "preview", cancel=run.cancelled)
        return {"path": str(path), "offset": off}
    except engine.Cancelled:
        raise
    except Exception as e:
        run.log(f"Visual check skipped for #{row['idx']}: {str(e)[:120]}")
        return None


def analyse_group(run, grp, ctx):
    """-> [(row, findings dict)]"""
    words, energy, how = window_words(run, grp["w0"], grp["w1"])
    grp["how"] = how
    grp["words"] = None if how.startswith("reused") else words
    # merged picture fetches first, so neighbouring moments share one download
    if run.cfg["visual"] and run.src.fmt("preview"):
        for a, b in footage.plan_windows([(r["t0"] - 3, r["t1"] + 3) for r in grp["rows"] if r.get("look", True)]):
            try:
                footage.ensure(run.pid, a, b, "preview", cancel=run.cancelled)
            except engine.Cancelled:
                raise
            except Exception as e:
                run.log(f"Preview fetch skipped: {str(e)[:120]}")
    out = []
    for row in grp["rows"]:
        if run.cancelled():
            raise engine.Cancelled()
        s1 = row["s1"]
        cand = {"start": row["t0"], "end": row["t1"], "peak_t": s1.get("peak_t"), "subs": s1["subs"], "title": s1.get("title"),
                "text": s1.get("transcript")}
        brief = ctx["brief"]
        by = (brief or {}).get("_by_profile") or {}
        if s1.get("profile_key") in by:          # look at it as the clip profile it was scored under
            brief = by[s1["profile_key"]]
        case = agents.Case(cand, words, energy, brief, ctx["target"], ctx["trend_re"], (ctx["lo"], ctx["hi"]),
                           visual=_vis_for(run, row), host=ctx.get("host"), model=ctx.get("model"),
                           vision_model=ctx.get("vision_model"), vision_host=ctx.get("vision_host"))
        with ThreadPoolExecutor(3) as ex:
            futs = {}
            for name, fn in agents.RUNNERS.items():
                futs[name] = ex.submit(_run_agent, run, row, name, fn, case)
            for name, f in futs.items():
                f.result()
        fin = _run_agent(run, row, "selector", agents.selector, case)
        out.append((row, {k: case.board.get(k) for k in ("conversation", "audio", "visual", "selector")}))
    return out


def _run_agent(run, row, name, fn, case):
    label = f"#{row['idx']} · {agents.AGENT_NAME[name]}"
    run.job("agent", f"{row['id']}:{name}", label, "running")
    try:
        f = fn(case)
        case.post(name, f)
        run.job("agent", f"{row['id']}:{name}", label, "done",
                {"summary": "; ".join(f.get("notes") or [])[:160], "score": f.get("total", f.get("humour", f.get("energy", f.get("score"))))})
        return f
    except Exception as e:
        traceback.print_exc()
        case.post(name, {"agent": name, "error": str(e)[:200], "notes": ["This analyst failed: " + str(e)[:120]]})
        run.job("agent", f"{row['id']}:{name}", label, "failed", err=str(e)[:200])
        return case.board[name]


# ---------------------------------------------------------------- ranking and the decision

_KEY_STOP = captions.STOP


def _content_words(text):
    return {w for w in re.findall(r"[a-z][a-z']{3,}", (text or "").lower()) if w not in _KEY_STOP}


def similar(a, b):
    """Two moments that say the same thing (a repeated joke, the same topic minutes apart)."""
    wa, wb = _content_words(a["text"]), _content_words(b["text"])
    if not wa or not wb:
        return False
    jac = len(wa & wb) / len(wa | wb)
    if jac >= 0.5:
        return True
    ka, kb = set(captions.keywords(a["text"], 3)), set(captions.keywords(b["text"], 3))
    return len(ka & kb) >= 2 and abs(a["start"] - b["start"]) < 180


def select(items, threshold, cap, relative=30, exceptional=False):
    """items: [{"row","sel"}] -> decisions. Ranks everything together. Each item gets ("accepted"|"rejected", reason).
    With exceptional, a stream may go past its limit, but only for a few clips rated queuerules.EXCEPTIONAL or higher."""
    import queuerules
    ranked = sorted(items, key=lambda it: it["sel"]["total"], reverse=True)
    top = ranked[0]["sel"]["total"] if ranked else 0
    floor = max(threshold, top - relative) if relative else threshold
    kept = []
    for it in ranked:
        s = it["sel"]
        if not s.get("eligible", True):
            it["decision"] = ("rejected", "Not eligible for the campaign: " + "; ".join(s.get("ineligible_why") or ["rules"]))
        elif any(not (s["end"] + 1.5 <= k["sel"]["start"] or s["start"] >= k["sel"]["end"] + 1.5) for k in kept):
            it["decision"] = ("rejected", "Overlaps a stronger clip from the same stretch")
        elif any(similar({"text": s.get("text"), "start": s["start"]}, {"text": k["sel"].get("text"), "start": k["sel"]["start"]})
                 for k in kept):
            it["decision"] = ("rejected", "Repeats a stronger moment")
        elif s["total"] < threshold:
            it["decision"] = ("rejected", f"Below the quality bar ({s['total']} < {threshold})")
        elif s["total"] < floor:
            it["decision"] = ("rejected", f"Much weaker than the best moments ({s['total']}, best is {top})")
        elif (queuerules.over_cap(len(kept), s["total"], cap) if exceptional and cap else len(kept) >= cap):
            it["decision"] = ("rejected", f"Not in the best {cap} of this video")
        else:
            it["decision"] = ("accepted", "Cleared the quality bar")
            kept.append(it)
    return ranked
