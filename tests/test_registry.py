"""Tests for the model manifest, promotion gate and reload-on-change loading."""

import os

from ml import registry


def test_fingerprint_changes_with_content_and_ignores_missing_files(tmp_path):
    a = tmp_path / "a.csv"
    a.write_text("x\n1\n")
    first = registry.fingerprint([a, tmp_path / "missing.csv"])
    assert first == registry.fingerprint([a])
    a.write_text("x\n2\n")
    assert registry.fingerprint([a]) != first


def test_gate_requires_beating_the_baseline():
    ok, why = registry.gate({"mae": 3.5, "base": 3.4}, None, "mae", "base")
    assert not ok and "does not beat" in why


def test_gate_accepts_a_first_model_that_beats_the_baseline():
    assert registry.gate({"mae": 3.3, "base": 3.4}, None, "mae", "base")[0]


def test_gate_rejects_a_clear_regression_but_tolerates_noise():
    live = {"mae": 3.0}
    assert registry.gate({"mae": 3.1, "base": 3.4}, live, "mae", "base")[0]
    ok, why = registry.gate({"mae": 3.3, "base": 3.4}, live, "mae", "base")
    assert not ok and "worse than the live" in why


def test_manifest_entries_are_merged_and_compared_by_fingerprint(tmp_path):
    path = tmp_path / "manifest.json"
    registry.write_entry("a", registry.make_entry("fp1", {"mae": 1.0, "base": 2.0}, "mae", "base"), path)
    registry.write_entry("b", registry.make_entry("fp2"), path)
    manifest = registry.read_manifest(path)
    assert set(manifest) == {"a", "b"}
    assert manifest["a"]["value"] == 1.0 and manifest["a"]["baseline_value"] == 2.0
    assert registry.is_current("a", "fp1", path) and not registry.is_current("a", "other", path)


def test_artifact_reloads_when_the_file_changes(tmp_path):
    path = tmp_path / "model.txt"
    loads = []
    art = registry.Artifact(lambda: path, lambda p: loads.append(1) or p.read_text())
    assert art.get() is None
    path.write_text("v1")
    assert art.get() == "v1" and art.get() == "v1" and len(loads) == 1
    path.write_text("v2")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert art.get() == "v2" and len(loads) == 2
