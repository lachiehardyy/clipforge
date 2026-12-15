"""Stage 1: the fast discovery scan.

Goal: find where in a recording the good moments probably are, across the WHOLE recording, without downloading it.

How: the recording is cut into overlapping sections (about ten minutes each). Each section is a small job:
    fetch only that section's audio (the smallest audio-bearing rendition, a few MB)  ->  loudness  ->  fast speech-to-text
    (+ a few tiny frames spread through it for "is something happening on screen")        ->  saved to the section cache.
Sections run side by side (fetching in parallel, speech-to-text one at a time because it uses every core). Because the
results are cached per section, a second look at the same recording, a changed brief, or a retry costs nothing.
When the sections are in, they are stitched together (each section owns its middle; the overlap only exists so nothing
that straddles a boundary is cut in half), every moment is scored with the existing scoring engine, and a shortlist is
chosen so that no single part of the stream crowds out the rest.
"""
import hashlib
import json
import re
import tempfile
import time
import traceback
from concurrent.futures import as_completed
from pathlib import Path

import numpy as np

import engine
import scoring
import source as srcmod

VERSION = 3


def plan_sections(r0, r1, sec_len=600.0, overlap=45.0):
    """Overlapping sections covering [r0, r1]. -> [{"i", "a", "b", "ca", "cb"}]. (a, b) is what is analysed; (ca, cb) is the
    part the section owns when results are stitched together."""
    total = max(0.0, r1 - r0)
    if total <= sec_len * 1.25:
        return [{"i": 0, "a": r0, "b": r1, "ca": r0, "cb": r1}]
    n = max(2, int(round(total / sec_len)))
    step = total / n
    out = []
    for i in range(n):
        ca, cb = r0 + i * step, r0 + (i + 1) * step
        a = max(r0, ca - overlap / 2) if i else r0
        b = min(r1, cb + overlap / 2) if i < n - 1 else r1
        out.append({"i": i, "a": round(a, 2), "b": round(b, 2), "ca": round(ca, 2), "cb": round(cb, 2)})
    return out


def spread_order(n):
    """Section order that covers the recording early: the middle, then the quarters, and so on (bit-reversal style), so
    that even a partial scan has looked at the start, the middle and the end rather than only the first hour."""
    if n <= 2:
        return list(range(n))
    seen, order = set(), []
    step = 1
    while step < n:
        step *= 2
    k = step
    while k >= 1:
        for i in range(0, n, k):
            if i not in seen:
                seen.add(i)
                order.append(i)
        k //= 2
    for i in range(n):
        if i not in seen:
            order.append(i)
    return order


def cache_path(data, src, sec, model, frames_every):
    h = hashlib.sha1(f"{src.key}|{sec['a']:.1f}|{sec['b']:.1f}|{model}|{frames_every}|v{VERSION}".encode()).hexdigest()[:24]
    d = Path(data) / "cache" / "sections"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{h}.json"


def _hms(t):
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def local_peaks(words, energy, a, b, style=None):
    """How many separate hot spots a section has (used for the live 'moments found' counter)."""
    try:
        tl = scoring.build_timeline(words, energy, style or {}, t_end=b)
        h = tl["heat"]
        sm = np.convolve(h, np.ones(5) / 5, mode="same")[int(a):int(b)]
        nz = sm[sm > 0]
        thr = max(1.2, float(np.percentile(nz, 90))) if len(nz) > 20 else 1.2
        taken = []
        for i in np.argsort(-sm):
            if sm[i] < thr:
                break
            if all(abs(i - t) >= 12 for t in taken):
                taken.append(int(i))
        return len(taken)
    except Exception:
        return 0


# ---------------------------------------------------------------- one section

def _captions_words(run, a, b):
    """Platform captions (YouTube) in place of listening, where they exist. -> words or None"""
    caps = run.src.info.get("captions") or {}
    if not caps:
        return None
    lang = next((l for l in caps if l.startswith("en")), next(iter(caps)))
    allw = run.captions_cache.get(lang)
    if allw is None:
        try:
            r = run.src.http.get(caps[lang]["url"], timeout=30)
            r.raise_for_status()
            run.src.meter.add("captions", len(r.content))
            allw = srcmod.captions_to_words(r.json())
        except Exception:
            allw = []
        run.captions_cache[lang] = allw
    if not allw:
        return None
    return [w for w in allw if a - 0.5 <= w["s"] <= b + 0.5]


def process_section(run, sec):
    """-> the section's saved result (see below). Raises on failure; the caller retries."""
    cfg, src = run.cfg, run.src
    model = cfg["stage1_model"]
    fe = cfg["frame_every"]
    cp = cache_path(run.data, src, sec, model, fe)
    if cp.exists():
        try:
            r = json.loads(cp.read_text())
            r["cached"] = True
            return r
        except Exception:
            cp.unlink(missing_ok=True)
    a, b = sec["a"], sec["b"]
    t0 = time.time()
    before = src.meter.total()
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "s.wav"
        got = src.audio_wav(a, b, wav, kind="stage1_audio", cancel=run.cancelled)
        start = got.get("start", a)
        energy = engine.audio_energy(wav, start)
        words = _captions_words(run, a, b)
        asr = "captions"
        if words is None:
            words = run.transcribe(wav, start, b - start, model)
            asr = model
    activity = []
    if fe:
        times = [t for t in np.arange(sec["ca"] + fe / 2, sec["cb"], fe)]
        if times:
            frames = src.frames([float(t) for t in times], cancel=run.cancelled, kind="stage1_frames")
            prev = None
            for t, f in zip(times, frames):
                if f is None:
                    prev = None
                    continue
                f = f.astype(np.float32)
                cur = {"t": round(float(t), 1), "bright": round(float(f.mean()), 1)}
                if prev is not None:
                    cur["diff"] = round(float(np.abs(f - prev).mean()), 2)
                prev = f
                activity.append(cur)
    res = {"a": a, "b": b, "start": start, "ca": sec["ca"], "cb": sec["cb"], "words": words, "energy": energy,
           "activity": activity, "asr": asr, "model": model, "method": got.get("method"),
           "bytes": src.meter.total() - before, "seconds": round(time.time() - t0, 1),
           "moments": local_peaks(words, energy, sec["ca"], sec["cb"])}
    tmp = cp.with_suffix(".tmp")
    tmp.write_text(json.dumps(res))
    tmp.replace(cp)
    res["cached"] = False
    return res


# ---------------------------------------------------------------- whole recording

def scan(run, sections, on_section=None):
    """Run every section (in coverage-first order, a few at a time). Failed sections are retried with a pause; if one
    still fails it is recorded as a gap, not hidden. -> {idx: result}"""
    from concurrent.futures import ThreadPoolExecutor
    results = {}
    errors = {}
    order = spread_order(len(sections))

    def work(i):
        sec = sections[i]
        label = f"{_hms(sec['a'])}–{_hms(sec['b'])}"
        last = None
        for attempt in range(1, run.cfg["retries"] + 1):
            if run.cancelled():
                raise engine.Cancelled()
            run.job("section", str(i), label, "running", attempts=attempt)
            try:
                r = process_section(run, sec)
                run.job("section", str(i), label, "cached" if r.get("cached") else "done",
                        {"moments": r["moments"], "bytes": r["bytes"], "seconds": r["seconds"], "asr": r["asr"],
                         "words": len(r["words"]), "method": r.get("method")}, attempts=attempt)
                return i, r
            except engine.Cancelled:
                raise
            except srcmod.SourceError as e:
                if e.kind in ("drm", "login"):
                    raise
                last = e
            except Exception as e:
                last = e
                traceback.print_exc()
            run.job("section", str(i), label, "retrying", err=str(last)[:200], attempts=attempt)
            time.sleep(min(1.5 * attempt, 6) * run.cfg["retry_pause"])
        run.job("section", str(i), label, "failed", err=str(last)[:300], attempts=run.cfg["retries"])
        return i, last

    with ThreadPoolExecutor(run.cfg["section_workers"]) as ex:
        futs = [ex.submit(work, i) for i in order]
        for f in as_completed(futs):
            i, r = f.result()
            if isinstance(r, dict):
                results[i] = r
            else:
                errors[i] = r
            if on_section:
                on_section(i, r, len(results) + len(errors))
    return results, errors


def stitch(sections, results, r0, r1):
    """Each section contributes only the part it owns. -> (words, energy, activity, gaps)"""
    words, activity, gaps = [], [], []
    step = 0.5
    n = int((r1 - r0) / step) + 1
    arr = np.full(n, -80.0, dtype=float)
    for sec in sections:
        r = results.get(sec["i"])
        if r is None:
            gaps.append([sec["ca"], sec["cb"]])
            continue
        ca, cb = sec["ca"], sec["cb"]
        last = sec["i"] == len(sections) - 1
        words += [w for w in r["words"] if ca <= w["s"] < cb or (last and w["s"] >= cb)]
        activity += [x for x in r["activity"] if ca <= x["t"] < cb]
        e = r["energy"]
        es, et0 = float(e.get("step", step)), float(e["t0"])
        for k, v in enumerate(e["db"]):
            t = et0 + k * es
            if ca <= t < cb or (last and t >= cb):
                j = int(round((t - r0) / step))
                if 0 <= j < n:
                    arr[j] = v
    words.sort(key=lambda w: w["s"])
    return words, {"t0": r0, "step": step, "db": [round(float(x), 1) for x in arr]}, activity, gaps


# ---------------------------------------------------------------- candidates

def shortlist(cands, pool, sections, floor, max_share=0.4):
    """Best moments first, never overlapping, and no single section may take more than `max_share` of the places, so the
    shortlist reflects the whole recording rather than its loudest hour."""
    cap = max(2, int(np.ceil(pool * max_share))) if len(sections) > 1 else pool
    used, chosen = {}, []

    def sec_of(c):
        mid = (c["start"] + c["end"]) / 2
        for s in sections:
            if s["ca"] <= mid < s["cb"]:
                return s["i"]
        return sections[-1]["i"]
    for c in sorted(cands, key=lambda c: c["total"], reverse=True):
        if c["total"] < floor or len(chosen) >= pool:
            continue
        if any(not (c["end"] + 2.0 <= k["start"] or c["start"] >= k["end"] + 2.0) for k in chosen):
            continue
        s = sec_of(c)
        if used.get(s, 0) >= cap:
            continue
        used[s] = used.get(s, 0) + 1
        c["section"] = s
        chosen.append(c)
    return chosen


def describe(c):
    peak = None
    if c.get("peak_t") is not None:
        for w in c["words"]:
            if w["s"] >= c["peak_t"] - 0.5:
                peak = w
                break
    quote = ""
    if peak:
        i = c["words"].index(peak)
        quote = " ".join(x["w"] for x in c["words"][max(0, i - 3):i + 7])
    # say what makes it stand out (loud, reactions, drama…), not how neatly it is cut
    plain = ("finished sentence", "straight into the action", "partway in")
    sig = [r for r in (c.get("reasons") or []) if not any(k in r for k in plain)]
    lead = ", ".join(sig[:2]) if sig else "A talkative stretch"
    return f"{lead}" + (f" · “{quote}”" if quote else "")


def to_records(cands, tl, activity, src_info, creator, buf_default):
    """The Stage 1 output for each candidate (what the dashboard and Stage 2 work from)."""
    med = float(np.median([x["diff"] for x in activity if "diff" in x])) if any("diff" in x for x in activity) else None
    out = []
    for c in cands:
        a, b = int(c["start"]), int(c["end"]) + 1
        loud = tl["loud"][a:b]
        vis = None
        if med is not None:
            near = [x["diff"] for x in activity if "diff" in x and c["start"] - 20 <= x["t"] <= c["end"] + 20]
            if near:
                ratio = float(np.mean(near)) / max(med, 0.01)
                vis = {"frames": len(near), "motion": "high" if ratio > 1.5 else "low" if ratio < 0.6 else "normal",
                       "ratio": round(ratio, 2)}
        buf = {"before": buf_default["before"] + (0 if c.get("clean_start", True) else 8),
               "after": buf_default["after"] + (0 if c.get("clean_end", True) else 4)}
        out.append({
            "streamer": creator, "source": {"url": src_info.get("url"), "key": src_info.get("key"), "title": src_info.get("title"),
                                            "platform": src_info.get("platform")},
            "start": round(c["start"], 2), "end": round(c["end"], 2), "section": c.get("section"),
            "description": describe(c), "transcript": c["text"],
            "audio": {"loud_max": round(float(loud.max()), 2) if len(loud) else 0, "loud_seconds": int((loud > 0.8).sum()),
                      "laughs": int(tl["laugh"][a:b].sum()), "reactions": int(tl["react"][a:b].sum())},
            "visual": vis, "reasons": c.get("reasons", []), "flags": c.get("flags", []),
            "initial": c["total"], "subs": c["subs"], "buffer": buf, "peak_t": c.get("peak_t"),
            "title": c.get("auto_title"), "words": None, "profile_key": c.get("profile_key"), "fits": c.get("fits")})
    return out
