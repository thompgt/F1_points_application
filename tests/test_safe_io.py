"""Crash-safe writes (safe_io.py) and refresh.py's backups."""

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

import safe_io


def test_write_replaces_whole_and_leaves_no_temp_file(tmp_path):
    target = tmp_path / "results.csv"
    target.write_text("old")
    safe_io.write_text(target, "new\n", newline="")
    assert target.read_text() == "new\n"
    assert [p.name for p in tmp_path.iterdir()] == ["results.csv"]


def test_a_crash_mid_write_keeps_the_old_file(tmp_path):
    target = tmp_path / "results.csv"
    target.write_text("good data")
    with pytest.raises(RuntimeError):
        with safe_io.atomic_path(target) as tmp:
            tmp.write_text("half writ")
            raise RuntimeError("disk pulled")
    assert target.read_text() == "good data"
    assert [p.name for p in tmp_path.iterdir()] == ["results.csv"]


def test_helpers_round_trip(tmp_path):
    safe_io.write_json(tmp_path / "m.json", {"a": 1})
    assert json.loads((tmp_path / "m.json").read_text()) == {"a": 1}
    safe_io.dump_joblib({"model": [1, 2]}, tmp_path / "m.joblib")
    import joblib
    assert joblib.load(tmp_path / "m.joblib") == {"model": [1, 2]}
    safe_io.to_csv(pd.DataFrame({"x": [1]}), tmp_path / "f.csv", index=False)
    assert (tmp_path / "f.csv").read_text().split() == ["x", "1"]
    safe_io.copy_file(tmp_path / "f.csv", tmp_path / "sub" / "g.csv")
    assert (tmp_path / "sub" / "g.csv").read_text() == (tmp_path / "f.csv").read_text()


def test_replace_retries_while_the_target_is_locked(monkeypatch, tmp_path):
    calls = []
    real = safe_io.os.replace

    def flaky(src, dst):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("file in use")
        real(src, dst)

    monkeypatch.setattr(safe_io.os, "replace", flaky)
    src = tmp_path / "a"
    src.write_text("x")
    safe_io.replace(src, tmp_path / "b", delay=0)
    assert len(calls) == 3 and (tmp_path / "b").read_text() == "x"


def test_replace_gives_up_eventually(monkeypatch, tmp_path):
    monkeypatch.setattr(safe_io.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(PermissionError):
        safe_io.replace(tmp_path / "a", tmp_path / "b", attempts=2, delay=0)


def _refresh():
    path = Path(__file__).resolve().parent.parent / "scripts" / "refresh.py"
    spec = importlib.util.spec_from_file_location("refresh_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_snapshot_backs_up_csvs_tyres_and_models_and_prunes(tmp_path):
    refresh = _refresh()
    data, backups = tmp_path / "data", tmp_path / "backups"
    (data / "models").mkdir(parents=True)
    (data / "results.csv").write_text("r")
    (data / "tyre.db").write_text("t")
    (data / "models" / "position.joblib").write_text("m")
    (data / "notes.txt").write_text("not backed up")

    first = refresh.snapshot(data, backups, keep=2)
    assert sorted(p.name for p in first.iterdir()) == ["models", "results.csv", "tyre.db"]
    assert (first / "models" / "position.joblib").read_text() == "m"

    for i in range(3):
        (backups / f"2000010{i}-000000").mkdir()   # older backups sort first
    (backups / ".99999999-999999.partial").mkdir()  # an interrupted backup
    latest = refresh.snapshot(data, backups, keep=2)
    kept = sorted(p.name for p in backups.iterdir() if not p.name.startswith("."))
    assert len(kept) == 2 and latest.name in kept

    (data / "results.csv").write_text("broken")
    refresh.restore(latest, data)
    assert (data / "results.csv").read_text() == "r"


def test_import_crash_is_not_mistaken_for_nothing_new(monkeypatch, tmp_path):
    refresh = _refresh()
    restored = []
    monkeypatch.setattr(refresh, "restore", lambda backup: restored.append(backup))
    monkeypatch.setattr(refresh, "_run", lambda script, *a: 1 if script == "import_jolpica.py" else 0)
    assert refresh.import_season(2026, tmp_path) is False
    assert restored == [tmp_path]

    monkeypatch.setattr(refresh, "_run", lambda script, *a: refresh.NOTHING_NEW if script == "import_jolpica.py" else 0)
    assert refresh.import_season(2026, tmp_path) is True
