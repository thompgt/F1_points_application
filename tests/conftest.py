import os
from pathlib import Path

import pytest

# The rate limiter's burst limit (10 req/sec) is easily tripped by a fast
# test suite hitting many endpoints back-to-back from the same TestClient
# host -- disable it for tests so we're testing app logic, not the limiter.
os.environ.setdefault("ENABLE_RATE_LIMITING", "false")
os.environ.setdefault("ENABLE_AI_RATE_LIMITING", "false")

from config import DATA_DIR  # noqa: E402  (after the env defaults above)

# The datasets are local-only: data/ is never in git, so CI has no CSVs.
# Tests marked needs_data are skipped there; locally, with data/ filled,
# every test runs.
DATA_PRESENT = (Path(DATA_DIR) / "results.csv").is_file()


def pytest_configure(config):
    config.addinivalue_line("markers", "needs_data: reads the local datasets in data/ (skipped when absent)")


def pytest_collection_modifyitems(config, items):
    if DATA_PRESENT:
        return
    skip = pytest.mark.skip(reason=f"needs the local datasets in {DATA_DIR} (not in git)")
    for item in items:
        if "needs_data" in item.keywords:
            item.add_marker(skip)
