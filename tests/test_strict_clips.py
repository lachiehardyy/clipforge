"""Only the very best moments of a stream become clips."""
import db
import orchestrator
import schema
import stage2



def _word(n):
    return "zork" + chr(97 + n // 26) + chr(97 + n % 26) + "ish"


def _items(scores):
    return [{"row": {"id": i}, "sel": {"total": s, "start": i * 400.0, "end": i * 400.0 + 30, "text": " ".join(_word(i * 6 + k) for k in range(6))}}
            for i, s in enumerate(scores)]


def test_defaults_are_strict():
    cfg = orchestrator.config({})
    assert cfg["quality_threshold"] == 72 and cfg["max_per_stream"] == 3


def test_a_real_stream_gives_three_not_thirteen():
    # the Stage 2 scores of Lachie's first Kick stream: 13 clips were made at the old bar, 12 were rejected
    scores = [37, 38, 72, 70, 74, 65, 76, 36, 58, 38, 73, 38, 64, 34, 38, 75, 32, 74, 72, 76, 78, 69, 67, 65, 78, 36, 66, 33,
              33, 55, 61, 73, 74, 36, 65, 36, 67, 36, 30]
    items = _items(scores)
    stage2.select(items, 72, 3, relative=10)
    kept = [it["sel"]["total"] for it in items if it["decision"][0] == "accepted"]
    assert sorted(kept, reverse=True) == [78, 78, 76]


def test_nothing_good_means_no_clips():
    items = _items([50, 60, 65, 71])
    stage2.select(items, 72, 3, relative=10)
    assert not [it for it in items if it["decision"][0] == "accepted"]


def test_old_default_bar_moves_up_but_a_chosen_one_stays(client):
    db.x("INSERT OR REPLACE INTO settings(user_id, key, value) VALUES(901, 'quality_threshold', '55')")
    db.x("INSERT OR REPLACE INTO settings(user_id, key, value) VALUES(902, 'quality_threshold', '80')")
    schema._m9_stricter()
    assert db.get_settings(901)["quality_threshold"] == "72"
    assert db.get_settings(902)["quality_threshold"] == "80"
