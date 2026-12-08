"""FastAPI app: wires middleware, routers and the MCP server together."""

import os
import warnings

from config import API_VERSION, CORS_ALLOW_CREDENTIALS, CORS_ORIGINS, ENABLE_RATE_LIMITING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from prometheus_fastapi_instrumentator import Instrumentator

from db import init_db
from health import router as health_router
from log_config import configure_logging
from middleware import add_middleware_stack, get_logger
from routers import (
    chat_router,
    constructors_router,
    drivers_router,
    head_to_head_router,
    pages_router,
    race_ml_router,
    export_router,
    races_router,
    simulation_router,
    standings_router,
)

init_db()

warnings.filterwarnings("ignore")

logger = get_logger()

app = FastAPI(
    title="F1 Points Calculator",
    description="Advanced Racing Analytics & Head-to-Head Comparisons API",
    version=API_VERSION,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json"
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=CORS_ALLOW_CREDENTIALS,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)

# Add custom middleware stack (error handling, logging, rate limiting, security)
add_middleware_stack(app, {
    'enable_rate_limiting': ENABLE_RATE_LIMITING,
    'requests_per_minute': int(os.getenv('RATE_LIMIT_PER_MINUTE', '60')),
    'requests_per_hour': int(os.getenv('RATE_LIMIT_PER_HOUR', '1000')),
    'burst_limit': int(os.getenv('RATE_LIMIT_BURST', '10')),
    # Empty by default: X-Forwarded-For is ignored unless the immediate peer is
    # a proxy you have named here. Set it to your load balancer's address range
    # when deploying behind one, or per-client limits collapse into one bucket.
    'trusted_proxies': os.getenv('TRUSTED_PROXIES', ''),
})

# Include health check routes
app.include_router(health_router)

# Prometheus metrics. instrument() adds per-request counters/histograms labelled by
# *route template* (/api/race/{race_id}, not /api/race/1052) -- concrete ids would
# mint a new time series per race. expose() serves the text exposition at /metrics,
# which is why health.py no longer defines a route of that name.
#
# Grouping status codes would collapse 404 and 422 into "4xx", but the error-rate
# panel wants to tell "season not in the dataset" apart from "bad request body".
Instrumentator(
    should_group_status_codes=False,
    excluded_handlers=["/metrics"],  # don't let the scrape inflate its own numbers
).instrument(app).expose(app, include_in_schema=False)

# Static assets (CSS, JS) and server-rendered page templates
app.mount("/static", StaticFiles(directory="static"), name="static")


app.include_router(pages_router)
app.include_router(standings_router)
app.include_router(head_to_head_router)
app.include_router(chat_router)
app.include_router(simulation_router)
app.include_router(races_router)
app.include_router(race_ml_router)
app.include_router(export_router)
app.include_router(drivers_router)
app.include_router(constructors_router)

# Mount FastMCP Server (SSE transport for Cloud Run & remote AI assistants)

try:
    from mcp_server import mcp as f1_mcp
    app.mount("/mcp", f1_mcp.sse_app())
    logger.info("FastMCP SSE server mounted at /mcp (SSE: /mcp/sse, messages: /mcp/messages)")
except Exception as mcp_err:
    logger.warning(f"Could not mount FastMCP SSE app: {mcp_err}")

# fastmcp installs its own log handler when imported; route it back through ours.
configure_logging()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

