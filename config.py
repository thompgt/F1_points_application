"""App settings read from the environment, in one place."""

import os

from dotenv import load_dotenv

# Load .env before anything reads the environment. db.py reads DATABASE_URL
# at import time, so config must be imported before db.
load_dotenv()

API_VERSION = os.getenv("API_VERSION", "1.0.0")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
ENABLE_RATE_LIMITING = os.getenv("ENABLE_RATE_LIMITING", "true").lower() == "true"
# fastf1 fetches qualifying telemetry over the network per driver pair per
# race -- opt-in only, since it can make /api/head-to-head slow/flaky in
# production if left on by default just because the package is installed.
ENABLE_FASTF1_QUALI_GAP = os.getenv("ENABLE_FASTF1_QUALI_GAP", "false").lower() == "true"
CORS_ORIGINS = os.getenv("CORS_ORIGINS", "*").split(",")
# Wildcard origins + credentials is invalid per the CORS spec (and a security
# smell) -- only allow credentialed requests when explicit origins are set.
CORS_ALLOW_CREDENTIALS = "*" not in CORS_ORIGINS

try:
    import fastf1  # noqa: F401
    FASTF1_AVAILABLE = True
except Exception:
    FASTF1_AVAILABLE = False
