"""Refresh the data and every ML artifact in one go.

    python scripts/refresh.py                  # import the current season, check, ingest laps, retrain
    python scripts/refresh.py --season 2025    # a specific season
    python scripts/refresh.py --no-import      # retrain on the data already in data/
    python scripts/refresh.py --fastf1         # tyre laps from FastF1 (needs F1_USERNAME/F1_PASSWORD)
    python scripts/refresh.py --force          # retrain even if the data has not changed; skip the gate

Steps, in order:

1. Back up the CSVs, tyre.db and the models (data/backups/, newest three kept),
   then import the season from Jolpica (scripts/import_jolpica.py) and its
   qualifying times (scripts/import_qualifying.py). An import that crashes is a
   failure, not "nothing new": import_jolpica exits 3 when there is nothing to add.
2. Validate with ``scripts/fetch_data.py --check``; on failure restore the
   CSVs from the backup and stop.
3. Ingest that season's lap-by-lap tyre data (scripts/ingest_fastf1.py).
4. Rebuild the data lake and data/warehouse.duckdb (python -m lake.build); the
   new data version is recorded next to every model trained below.
5. For each artifact (tyre model, position model, RAG index): skip it if its
   input fingerprint matches the manifest, otherwise retrain. A model goes live
   only through the promotion gate in ml/registry.py.

The running app picks the new artifacts up on its next request. Run it after
race weekends, e.g. from Windows Task Scheduler on Monday mornings. The data
never leaves this machine, so this cannot run in GitHub Actions.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import safe_io  # noqa: E402
from config import DATA_DIR  # noqa: E402
from ml import registry  # noqa: E402

BACKUP_DIR = DATA_DIR / "backups"
KEEP_BACKUPS = 3
BACKUP_FILES = ["*.csv", "tyre.db"]
BACKUP_DIRS = ["models"]
NOTHING_NEW = 3  # import_jolpica's exit code when there is nothing to import

POSITION_INPUTS = ["results.csv", "races.csv", "qualifying.csv"]
TYRE_INPUTS = ["tyre.db"]
RAG_INPUTS = ["results.csv", "races.csv", "drivers.csv", "constructors.csv", "circuits.csv",
              "driver_standings.csv", "seasons.csv", "tyre.db"]


def _run(script: str, *args: str) -> int:
    print(f"\n$ python scripts/{script} {' '.join(args)}", flush=True)
    return subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], cwd=ROOT).returncode


def _inputs(names: list[str]) -> list[Path]:
    return [DATA_DIR / n for n in names]


# --- data ---------------------------------------------------------------------

def snapshot(data_dir: Path = DATA_DIR, backup_dir: Path = BACKUP_DIR, keep: int = KEEP_BACKUPS) -> Path:
    """Copy the source data and models into backup_dir/<timestamp>/.

    Built under a hidden temp name and renamed when complete, so a crash halfway
    never leaves a partial backup that pruning would then keep over a good one.
    """
    target = backup_dir / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    staging = backup_dir / f".{target.name}.partial"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for pattern in BACKUP_FILES:
        for path in data_dir.glob(pattern):
            shutil.copy2(path, staging / path.name)
    for name in BACKUP_DIRS:
        if (data_dir / name).is_dir():
            shutil.copytree(data_dir / name, staging / name)
    staging.rename(target)
    complete = sorted(p for p in backup_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    for old in complete[:-keep]:
        shutil.rmtree(old)
    return target


def restore(backup: Path, data_dir: Path = DATA_DIR) -> None:
    """Put the backed-up CSVs back, each swapped in whole (safe_io)."""
    for csv in backup.glob("*.csv"):
        safe_io.copy_file(csv, data_dir / csv.name)


def import_season(season: int, backup: Path) -> bool:
    code = _run("import_jolpica.py", str(season))
    if code == NOTHING_NEW:
        print("Nothing new from Jolpica.")
    elif code != 0:
        print(f"Import failed (exit {code}): restoring the CSVs from {backup}.")
        restore(backup)
        return False
    if _run("import_qualifying.py", str(season)) != 0:
        print("No qualifying imported for this season; carrying on.")
    if _run("fetch_data.py", "--check") != 0:
        print(f"Data check failed after the import: restoring the CSVs from {backup}.")
        restore(backup)
        return False
    return True


# --- artifacts ------------------------------------------------------------------

def _promote(name: str, model, metrics: dict, metric: str, baseline: str,
             model_path: Path, metrics_path: Path, fp: str, force: bool) -> str:
    live = json.loads(metrics_path.read_text()) if metrics_path.is_file() else None
    ok, why = registry.gate(metrics, live, metric, baseline)
    if ok or force:
        model_path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.write_json(metrics_path, metrics)
        safe_io.dump_joblib(model, model_path)  # last: its mtime is what the app watches
        registry.write_entry(name, registry.make_entry(fp, metrics, metric, baseline))
        return f"promoted ({why}{', forced' if force and not ok else ''})"
    safe_io.dump_joblib(model, model_path.with_suffix(".candidate.joblib"))
    safe_io.write_json(metrics_path.with_suffix(".candidate.json"), metrics)
    return f"kept the live model: {why}"


def refresh_tyre_model(force: bool) -> str:
    from ml import degradation
    fp = registry.fingerprint(_inputs(TYRE_INPUTS))
    if not force and registry.is_current("degradation", fp):
        return "unchanged data, skipped"
    try:
        res = degradation.train()
    except RuntimeError as exc:
        return f"not trained: {exc}"
    return _promote("degradation", res.model, res.metrics, "mae_s", "naive_median_mae_s",
                    degradation.MODEL_PATH, degradation.METRICS_PATH, fp, force)


def refresh_position_model(force: bool) -> str:
    from ml import position_model
    fp = f"{registry.fingerprint(_inputs(POSITION_INPUTS))}-{position_model.TRAINING_VERSION}"
    if not force and registry.is_current("position", fp):
        return "unchanged data, skipped"
    model, metrics = position_model.train()
    return _promote("position", model, metrics, "mae_positions", "grid_baseline_mae_positions",
                    position_model.MODEL_PATH, position_model.METRICS_PATH, fp, force)


def refresh_outcome_model(force: bool) -> str:
    from ml import outcome_model
    fp = registry.fingerprint(_inputs(POSITION_INPUTS))
    if not force and registry.is_current("outcomes", fp):
        return "unchanged data, skipped"
    model, metrics = outcome_model.train()
    return _promote("outcomes", model, metrics, "brier_mean", "grid_baseline_brier_mean",
                    outcome_model.MODEL_PATH, outcome_model.METRICS_PATH, fp, force)


def refresh_rag(force: bool) -> str:
    from ml import race_rag
    fp = registry.fingerprint(_inputs(RAG_INPUTS))
    if not force and registry.is_current("race_rag", fp):
        return "unchanged data, skipped"
    retriever = race_rag.build_index()
    registry.write_entry("race_rag", registry.make_entry(fp))
    return f"rebuilt ({len(retriever.docs)} documents)"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--season", type=int, default=date.today().year)
    parser.add_argument("--no-import", action="store_true", help="skip the Jolpica import and data check")
    parser.add_argument("--no-tyres", action="store_true", help="skip the lap-by-lap tyre ingest")
    parser.add_argument("--fastf1", action="store_true", help="ingest tyre laps from FastF1 instead of Ergast")
    parser.add_argument("--force", action="store_true", help="retrain everything and bypass the promotion gate")
    parser.add_argument("--any-sklearn", action="store_true",
                        help="train even if scikit-learn differs from the requirements.txt pin")
    args = parser.parse_args(argv)

    # A model pickled by one scikit-learn version often cannot be loaded by
    # another, so train with exactly the version the app runs with.
    import sklearn
    pinned = registry.pinned_sklearn()
    if pinned and sklearn.__version__ != pinned and not args.any_sklearn:
        print(f"scikit-learn {sklearn.__version__} is installed here, but the app pins {pinned}: "
              f"the app could not load these models. Run with the project's environment "
              f"(e.g. .venv/Scripts/python scripts/refresh.py), or pass --any-sklearn.")
        return 2

    backup = snapshot()
    print(f"Backup of the CSVs, tyre.db and models: {backup}")
    if not args.no_import and not import_season(args.season, backup):
        return 1
    if not args.no_tyres:
        source = ["--source", "fastf1"] if args.fastf1 else []
        if _run("ingest_fastf1.py", "--years", str(args.season), *source) != 0:
            print("Some races failed to ingest; training on what was stored.")

    try:
        from lake import build as lake_build
        lake = lake_build.build()
        print()
        print(f"data lake          version {lake['version']} "
              f"({'built' if lake['rebuilt'] else 'unchanged'})", flush=True)
    except Exception as exc:  # the app still runs from the CSVs without it
        print()
        print(f"data lake          FAILED: {exc}", flush=True)

    print()
    failed = False
    for name, step in (("tyre model", refresh_tyre_model), ("position model", refresh_position_model),
                       ("outcome odds", refresh_outcome_model),
                       ("race notes index", refresh_rag)):
        try:
            print(f"{name:<18} {step(args.force)}", flush=True)
        except Exception as exc:  # one artifact failing should not stop the others
            failed = True
            print(f"{name:<18} FAILED: {exc}", flush=True)
    print(f"\nManifest: {registry.MANIFEST_PATH}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
