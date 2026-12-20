"""Who is talking: tells two voices apart in a clip, so each person's captions can have their own colour.

Lightweight on purpose (numpy only, a fraction of a second per clip): the clip's speech is split into runs between
pauses, each run gets a voice fingerprint (the shape of its sound spectrum and the pitch of the voice), and the runs
are sorted into two groups. Captions only get two colours when the two groups are clearly different voices; when it
isn't clear (one person, two similar voices, loud game sound) every caption stays one colour, because a wrong colour is
worse than none.
"""
import subprocess

import numpy as np

import engine

SR = 16000
MIN_RUN = 0.35            # runs shorter than this are too short to fingerprint: they follow their neighbours
MIN_SEPARATION = 0.45     # how clearly the two groups must differ (mean silhouette, 0..1)
MIN_SHARE = 0.12          # the quieter of the two must speak at least this share of the clip


def _audio(video, t0, dur):
    r = subprocess.run([engine.ffmpeg(), "-loglevel", "error", "-ss", f"{max(0.0, t0):.3f}", "-t", f"{dur:.3f}",
                        "-i", str(video), "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                       capture_output=True, timeout=120)
    if len(r.stdout) < SR:
        return None
    return np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0


def runs(words, gap=0.25):
    """Word index ranges spoken without a pause (and not across a sentence end): [(i, j)] inclusive."""
    out, i = [], 0
    for k in range(1, len(words) + 1):
        if k == len(words) or float(words[k]["s"]) - float(words[k - 1]["e"]) > gap \
                or str(words[k - 1]["w"]).rstrip('"\'').endswith((".", "?", "!")):
            out.append((i, k - 1))
            i = k
    return out


def _mel_bank(n_fft=512, n_mels=26, lo=80.0, hi=4000.0):
    mel = lambda f: 2595 * np.log10(1 + f / 700.0)
    inv = lambda m: 700 * (10 ** (m / 2595.0) - 1)
    pts = inv(np.linspace(mel(lo), mel(hi), n_mels + 2))
    bins = np.floor((n_fft + 1) * pts / SR).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        a, b, c = bins[m - 1], bins[m], bins[m + 1]
        for k in range(a, b):
            fb[m - 1, k] = (k - a) / max(b - a, 1)
        for k in range(b, c):
            fb[m - 1, k] = (c - k) / max(c - b, 1)
    return fb


_FB = None
_DCT = None


def fingerprint(x):
    """Voice fingerprint of a stretch of speech: mean MFCC 1-12, their spread, and the median pitch. None if too quiet."""
    global _FB, _DCT
    if _FB is None:
        _FB = _mel_bank()
        n = 26
        _DCT = np.cos(np.pi / n * (np.arange(n)[None, :] + 0.5) * np.arange(13)[:, None]).astype(np.float32)
    win, hop = 400, 160
    if len(x) < win * 3:
        return None
    nfr = 1 + (len(x) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(nfr)[:, None]
    fr = x[idx] * np.hanning(win).astype(np.float32)
    energy = 10 * np.log10((fr ** 2).mean(axis=1) + 1e-10)
    voiced = energy > max(energy.max() - 25, -55)
    if voiced.sum() < 8:
        return None
    fr = fr[voiced]
    spec = np.abs(np.fft.rfft(fr, 512)) ** 2
    mfcc = (_DCT @ np.log(spec @ _FB.T + 1e-8).T).T[:, 1:13]
    # pitch: autocorrelation of 40 ms frames, 70-350 Hz
    win2 = 640
    pitch = []
    if len(x) >= win2 * 2:
        n2 = 1 + (len(x) - win2) // (hop * 2)
        idx2 = np.arange(win2)[None, :] + hop * 2 * np.arange(n2)[:, None]
        f2 = x[idx2] * np.hanning(win2).astype(np.float32)
        e2 = 10 * np.log10((f2 ** 2).mean(axis=1) + 1e-10)
        f2 = f2[e2 > max(e2.max() - 20, -50)]
        if len(f2):
            ac = np.fft.irfft(np.abs(np.fft.rfft(f2, 2048)) ** 2)[:, :400]
            lo, hi = SR // 350, SR // 70
            lag = lo + np.argmax(ac[:, lo:hi], axis=1)
            strength = ac[np.arange(len(ac)), lag] / (ac[:, 0] + 1e-9)
            pitch = (SR / lag)[strength > 0.3]
    p = float(np.log(np.median(pitch))) if len(pitch) >= 3 else np.nan
    return np.concatenate([mfcc.mean(axis=0), mfcc.std(axis=0) * 0.5, [p * 6.0]])


def _kmeans2(X, iters=30, tries=8, seed=7):
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(tries):
        c = X[rng.choice(len(X), 2, replace=False)]
        for _ in range(iters):
            d = ((X[:, None, :] - c[None, :, :]) ** 2).sum(axis=2)
            lab = d.argmin(axis=1)
            if lab.min() == lab.max():
                break
            nc = np.array([X[lab == k].mean(axis=0) for k in (0, 1)])
            if np.allclose(nc, c):
                break
            c = nc
        inertia = ((X - c[lab]) ** 2).sum()
        if lab.min() != lab.max() and (best is None or inertia < best[0]):
            best = (inertia, lab)
    return None if best is None else best[1]


def _silhouette(X, lab):
    d = np.sqrt(((X[:, None, :] - X[None, :, :]) ** 2).sum(axis=2))
    s = []
    for i in range(len(X)):
        same = lab == lab[i]
        if same.sum() <= 1:
            s.append(0.0)
            continue
        a = d[i, same].sum() / (same.sum() - 1)
        b = d[i, ~same].mean()
        s.append((b - a) / max(a, b, 1e-9))
    return float(np.mean(s))


def label(video, t0, dur, words, audio=None):
    """A speaker number (0 = whoever talks first, 1 = the other) for each of `words` (source seconds), or None when
    there aren't clearly two voices. Never raises."""
    try:
        return _label(video, t0, dur, words, audio)
    except Exception:
        return None


def _label(video, t0, dur, words, audio=None):
    if len(words) < 12:
        return None
    x = audio if audio is not None else _audio(video, t0, dur)
    if x is None:
        return None
    rs = runs(words)
    feats, keep = [], []
    for k, (i, j) in enumerate(rs):
        a, b = float(words[i]["s"]) - t0, float(words[j]["e"]) - t0
        if b - a < MIN_RUN:
            continue
        seg = x[max(0, int(a * SR)):max(0, int(b * SR))]
        f = fingerprint(seg)
        if f is not None:
            feats.append(f)
            keep.append(k)
    if len(feats) < 4:
        return None
    X = np.array(feats, dtype=np.float64)
    if np.isnan(X[:, -1]).any():          # no pitch for some runs: fill with the middle value
        col = X[:, -1]
        col[np.isnan(col)] = np.nanmedian(col) if np.isfinite(np.nanmedian(col)) else 0.0
    sd = X.std(axis=0)
    X = (X - X.mean(axis=0)) / np.where(sd > 1e-6, sd, 1.0)
    _u, _s, vt = np.linalg.svd(X, full_matrices=False)       # the 3 directions voices differ most along
    X = X @ vt[:3].T
    lab = _kmeans2(X)
    # each voice must have several runs: one odd run (a shout, a laugh) is not a second person
    if lab is None or min((lab == 0).sum(), (lab == 1).sum()) < max(2, 0.2 * len(lab)):
        return None
    if _silhouette(X, lab) < MIN_SEPARATION:
        return None
    run_lab = [None] * len(rs)
    for k, l in zip(keep, lab):
        run_lab[k] = int(l)
    secs = [0.0, 0.0]
    for k, (i, j) in enumerate(rs):
        if run_lab[k] is not None:
            secs[run_lab[k]] += float(words[j]["e"]) - float(words[i]["s"])
    if min(secs) < MIN_SHARE * sum(secs):
        return None
    # short runs take the label of the run before them (or after, at the start)
    for k in range(len(rs)):
        if run_lab[k] is None:
            prev = next((run_lab[m] for m in range(k - 1, -1, -1) if run_lab[m] is not None), None)
            run_lab[k] = prev if prev is not None else next(run_lab[m] for m in range(k + 1, len(rs)) if run_lab[m] is not None)
    first = run_lab[0]
    out = [0] * len(words)
    for k, (i, j) in enumerate(rs):
        for w in range(i, j + 1):
            out[w] = 0 if run_lab[k] == first else 1
    return out
