"""Viral Judge and Hook Detector: spec weights, recommendation bands, hook finding, honest wording."""
import judge


def _cand(text, subs, start=100.0, end=130.0, peak=118.0, words=None):
    c = {"start": start, "end": end, "text": text, "subs": subs, "peak_t": peak, "flags": []}
    if words:
        c["words"] = words
    return c


def test_weights_follow_spec():
    assert judge.WEIGHTS == {"hook": 0.40, "engagement": 0.25, "viral": 0.20, "trend": 0.15}
    assert abs(sum(judge.WEIGHTS.values()) - 1) < 1e-9


def test_total_is_weighted_sum_of_categories():
    j = judge.evaluate(_cand("No way bro! He hit the clutch. Let's go!", {"hook": 80, "flow": 70, "value": 80, "trend": 60}))
    s = j["scores"]
    want = round(0.4 * s["hook"] + 0.25 * s["engagement"] + 0.2 * s["viral"] + 0.15 * s["trend"])
    assert abs(j["total"] - want) <= 1
    for k in ("hook", "engagement", "viral", "trend"):
        assert j["explain"][k]


def test_recommendation_bands():
    hi = judge.evaluate(_cand("No way bro! What the hell just happened? Let's go! Chat is going insane!",
                              {"hook": 95, "flow": 90, "value": 95, "trend": 90}))
    lo = judge.evaluate(_cand("so yeah um anyway we will see what happens later on I guess",
                              {"hook": 20, "flow": 30, "value": 20, "trend": 20}))
    assert hi["recommendation"] == "publish"
    assert lo["recommendation"] == "reject"


def test_never_claims_certainty():
    j = judge.evaluate(_cand("Bro what!", {"hook": 99, "flow": 99, "value": 99, "trend": 99}))
    assert "not a prediction" in j["note"].lower()
    assert "probability" not in str(j).lower() and "guarantee" not in str(j).lower()


def test_hook_detector_prefers_early_punchy_line():
    words = []
    t = 100.0
    for sent in ["so um yeah anyway.", "Wait, he just stole ten thousand dollars?", "and then we talked about the weather for a bit."]:
        for w in sent.split():
            words.append({"w": w, "s": t, "e": t + 0.3})
            t += 0.35
    h = judge.detect_hook(_cand(" ".join(w["w"] for w in words), {}, words=words))
    assert h["sentence"].startswith("Wait, he just stole")
    assert h["early"] and h["t"] < 3
    assert "money" in h["why"] or "question" in h["why"]


def test_stream_first_criteria_are_mapped():
    subs = {"hook": 70, "entertainment": 80, "retention": 60, "engagement": 70, "context": 60, "payoff": 90,
            "shortform": 70, "campaign": 50}
    j = judge.evaluate(_cand("Let's go!", subs))
    assert j["scores"]["engagement"] == 70
    assert j["scores"]["viral"] >= 75


def test_length_limits_flagged_and_duration_in_range():
    j = judge.evaluate(_cand("Bro no way.", {"hook": 60, "flow": 60, "value": 60, "trend": 60}, start=0, end=12, peak=6))
    assert any("minimum" in w for w in j["weaknesses"])
    assert 20 <= j["duration"] <= 60


def test_caption_style_and_layout_choices():
    g = judge.evaluate(_cand("He got the clutch kill in ranked and chat went crazy, gg", {"hook": 60, "flow": 60, "value": 60, "trend": 60}))
    assert g["caption_style"] in judge.CAPTION_STYLES
    assert g["caption_style"] == "gaming" and g["layout"] == "split"
