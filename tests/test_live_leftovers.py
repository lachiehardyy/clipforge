import time

import storage


def test_leftover_live_folders_are_deleted(tmp_path, monkeypatch):
    import live
    monkeypatch.setattr(storage, "DATA", tmp_path)
    root = tmp_path / "live"
    for name in ("7", "35", "cuts", "99"):
        (root / name).mkdir(parents=True)
        (root / name / "seg_000_00001.ts").write_bytes(b"x" * 1000)
    old = time.time() - 3600
    import os
    for name in ("7", "35", "cuts"):
        os.utime(root / name, (old, old))
    monkeypatch.setattr(live, "_sessions", {35: object()})
    n, freed = storage._tidy_live_leftovers()
    assert n == 1 and freed == 1000
    assert not (root / "7").exists()          # stopped session: gone
    assert (root / "35").exists()             # being watched right now: kept
    assert (root / "cuts").exists()           # the clipper's cuts are tidied elsewhere
    assert (root / "99").exists()             # just created: its session may still be starting


def test_large_v3_runs_as_turbo_on_small_macs(monkeypatch):
    import engine
    monkeypatch.setattr(storage, "ram_gb", lambda: 8.0)
    assert engine.speech_model("large-v3") == "large-v3-turbo"
    assert engine.speech_model("small") == "small"
    monkeypatch.setattr(storage, "ram_gb", lambda: 24.0)
    assert engine.speech_model("large-v3") == "large-v3"


def test_small_mac_works_on_one_recording_at_a_time(monkeypatch):
    monkeypatch.setattr(storage, "ram_gb", lambda: 8.0)
    monkeypatch.setattr(storage, "on_battery", lambda: False)
    cfg = storage.limit_workers({"project_workers": 2, "section_workers": 3, "stage2_workers": 2})
    assert cfg["project_workers"] == 1 and cfg["section_workers"] == 2 and cfg["stage2_workers"] == 1
