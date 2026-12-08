#!/usr/bin/env python3
"""Check, fetch and regenerate the F1 datasets this app reads.

Every dataset lives in ``data/`` (``DATA_DIR``), and none of it is in git: a
fresh clone runs ``--fetch`` first. Three groups of files, not the same kind of
thing:

**Required seed CSVs** -- ``results``, ``races``, ``drivers``, ``seasons``,
``constructors``, ``driver_standings``, ``constructor_standings``.
``load_data()`` falls back to them whenever the database is unreachable or
unseeded, the health probe checks for them, and the test suite scores whole eras
of ``results.csv`` against Ergast's own points column. A clone without them
cannot start.

**Optional bulk CSVs** -- ``lap_times`` (18 MB), ``constructor_results``,
``circuits``. The app does not read them; ``scripts/ingest_fastf1.py`` uses
``lap_times`` to build tyre stints.

**Derived files** -- ``adjusted_results.csv`` is output, not input: it is what
``adjusted_points.py`` writes. Regenerate it with ``--regenerate-adjusted``.

Usage::

    python scripts/fetch_data.py --fetch    # fresh clone: download every CSV into data/
    python scripts/fetch_data.py --fetch --kaggle   # rebuild from Kaggle + Jolpica instead
    python scripts/fetch_data.py --package f1-data.zip  # zip data/ for the "data" release
    python scripts/fetch_data.py            # report what is present
    python scripts/fetch_data.py --check    # exit 1 if a required file is bad (CI)
    python scripts/fetch_data.py --fetch-optional
    python scripts/fetch_data.py --regenerate-adjusted
"""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import DATA_DIR  # noqa: E402

DATA = str(DATA_DIR)

# Upstream: the Kaggle mirror of the Ergast database, which is where these CSVs
# came from. Ergast itself was retired at the end of 2024; scripts/import_jolpica.py
# appends 2025 onwards from Jolpica, its community continuation.
KAGGLE_DATASET = "rohanrao/formula-1-world-championship-1950-2020"
KAGGLE_URL = f"https://www.kaggle.com/datasets/{KAGGLE_DATASET}"

# Where --fetch downloads the CSVs from by default: a zip attached to the "data"
# release of this repo. Publish a new one with --package (see the README).
DEFAULT_DATA_URL = "https://github.com/thompgt/F1_points_application/releases/download/data/f1-data.zip"

# name -> (minimum plausible row count, columns that must exist)
REQUIRED = {
    "results.csv": (20000, ("resultId", "raceId", "driverId", "positionText", "positionOrder", "points", "rank")),
    "races.csv": (1000, ("raceId", "year", "round", "name")),
    "drivers.csv": (800, ("driverId", "forename", "surname")),
    "seasons.csv": (70, ("year",)),
    "constructors.csv": (200, ("constructorId", "name")),
    "driver_standings.csv": (30000, ("driverStandingsId", "raceId", "driverId", "points")),
    "constructor_standings.csv": (10000, ("constructorStandingsId", "raceId", "constructorId", "points", "position")),
}

OPTIONAL = (
    "lap_times.csv",
    "constructor_results.csv",
    "circuits.csv",
)


def _read_header_and_count(path):
    """Row count and header of a CSV, without pulling 18 MB into a DataFrame."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        header = handle.readline().strip().lstrip("﻿")
        rows = sum(1 for _ in handle)
    return [column.strip().strip('"') for column in header.split(",")], rows


def check(verbose: bool = True) -> int:
    """Validate the required CSVs. Returns the number of problems found."""
    problems = []

    for name, (min_rows, needed_columns) in REQUIRED.items():
        path = os.path.join(DATA, name)
        if not os.path.isfile(path):
            problems.append(f"{name}: missing")
            continue

        columns, rows = _read_header_and_count(path)
        missing = [column for column in needed_columns if column not in columns]
        if missing:
            problems.append(f"{name}: missing column(s) {', '.join(missing)}")
        elif rows < min_rows:
            # A truncated file is worse than a missing one: the app starts and
            # quietly serves a partial championship.
            problems.append(f"{name}: only {rows} rows, expected at least {min_rows}")
        elif verbose:
            print(f"  ok       {name:<24} {rows:>6} rows")

    if verbose:
        for name in OPTIONAL:
            present = os.path.isfile(os.path.join(DATA, name))
            print(f"  {'present ' if present else 'absent  '} {name:<24} (optional, unused by the app)")

        derived = os.path.join(DATA, "adjusted_results.csv")
        state = "present" if os.path.isfile(derived) else "absent"
        print(f"  {state:<8} {'adjusted_results.csv':<24} (derived; --regenerate-adjusted)")

    for problem in problems:
        print(f"  FAIL     {problem}", file=sys.stderr)
    return len(problems)


def fetch_optional() -> int:
    """Download the optional bulk CSVs from Kaggle, if the CLI is configured."""
    try:
        subprocess.run(["kaggle", "--version"], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        print(
            "The Kaggle CLI is not available or not authenticated.\n"
            f"  pip install kaggle, put an API token in ~/.kaggle/kaggle.json, then rerun.\n"
            f"  Or download by hand from {KAGGLE_URL} and unzip into {DATA}.\n"
            f"  These files are optional: nothing in the app reads them.",
            file=sys.stderr,
        )
        return 1

    for name in OPTIONAL:
        print(f"fetching {name} ...")
        subprocess.run(
            ["kaggle", "datasets", "download", "-d", KAGGLE_DATASET, "-f", name, "-p", DATA, "--unzip"],
            check=True,
        )
    return 0


def fetch_all(url: str | None = None, kaggle: bool = False) -> int:
    """Fill DATA_DIR on a fresh clone. The CSVs are not in git.

    By default a zip of the CSVs is unpacked into DATA_DIR: ``--url``, else
    ``F1_DATA_URL``, else this repo's "data" release. With ``kaggle`` the
    Kaggle snapshot is downloaded instead (needs the Kaggle CLI and a token) and
    scripts/import_jolpica.py appends the seasons after it.
    """
    os.makedirs(DATA, exist_ok=True)
    url = url or os.getenv("F1_DATA_URL") or DEFAULT_DATA_URL
    if not kaggle:
        print(f"downloading {url} ...")
        request = urllib.request.Request(url, headers={"User-Agent": "f1-adjusted-fetch"})
        with urllib.request.urlopen(request, timeout=300) as response:
            archive = zipfile.ZipFile(io.BytesIO(response.read()))
        written = 0
        for member in archive.infolist():
            name = os.path.basename(member.filename)
            if member.is_dir() or not name.endswith(".csv"):
                continue  # basename only: a crafted path cannot escape DATA_DIR
            with archive.open(member) as src, open(os.path.join(DATA, name), "wb") as dst:
                dst.write(src.read())
            written += 1
        print(f"wrote {written} CSV file(s) to {DATA}")
        return 0 if check(verbose=True) == 0 else 1

    try:
        subprocess.run(["kaggle", "--version"], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        print(
            "The Kaggle CLI is not available.\n"
            "  pip install kaggle, put an API token in ~/.kaggle/kaggle.json, then rerun.\n"
            f"  Or download by hand from {KAGGLE_URL} and unzip into {DATA}.",
            file=sys.stderr,
        )
        return 1
    for name in (*REQUIRED, *OPTIONAL):
        print(f"fetching {name} ...")
        subprocess.run(
            ["kaggle", "datasets", "download", "-d", KAGGLE_DATASET, "-f", name, "-p", DATA, "--unzip"],
            check=True,
        )
    print("appending recent seasons from Jolpica ...")
    code = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "import_jolpica.py")], cwd=ROOT).returncode
    return code or (0 if check(verbose=True) == 0 else 1)


def package(out: str) -> int:
    """Zip every CSV in DATA_DIR into ``out``, ready to attach to the "data" release."""
    if check(verbose=False):
        print("Fix the required CSVs before packaging them.", file=sys.stderr)
        return 1
    names = sorted(n for n in os.listdir(DATA) if n.endswith(".csv"))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.write(os.path.join(DATA, name), name)
    print(f"wrote {out} ({len(names)} CSVs). Publish it with:")
    print(f"  gh release upload data {out} --clobber")
    return 0


def regenerate_adjusted() -> int:
    """Rebuild adjusted_results.csv from results.csv via adjusted_points.py."""
    script = os.path.join(ROOT, "adjusted_points.py")
    if not os.path.isfile(script):
        print("adjusted_points.py is gone; nothing to regenerate.", file=sys.stderr)
        return 1
    print("running adjusted_points.py ...")
    return subprocess.run([sys.executable, script], cwd=ROOT).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="exit non-zero if a required CSV is missing or short")
    parser.add_argument("--fetch", action="store_true", help="download every CSV into DATA_DIR (fresh clone)")
    parser.add_argument("--url", help="zip of the CSVs to unpack (default: $F1_DATA_URL, else the repo's data release)")
    parser.add_argument("--kaggle", action="store_true", help="with --fetch: rebuild from Kaggle + Jolpica instead")
    parser.add_argument("--package", metavar="ZIP", help="zip every CSV in DATA_DIR for the data release")
    parser.add_argument("--fetch-optional", action="store_true", help="download the untracked bulk CSVs from Kaggle")
    parser.add_argument("--regenerate-adjusted", action="store_true", help="rebuild adjusted_results.csv")
    args = parser.parse_args()

    if args.fetch:
        return fetch_all(args.url, args.kaggle)
    if args.package:
        return package(args.package)
    if args.fetch_optional:
        return fetch_optional()
    if args.regenerate_adjusted:
        return regenerate_adjusted()

    print("F1 datasets:")
    problems = check(verbose=not args.check)

    if problems:
        print(
            f"\n{problems} problem(s) with the required seed CSVs.\n"
            f"The CSVs are not in git: `python scripts/fetch_data.py --fetch` downloads them.\n"
            f"Otherwise re-download from {KAGGLE_URL}.",
            file=sys.stderr,
        )
        return 1

    if not args.check:
        print("\nAll required seed CSVs look good.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
