"""
Middleware components for the F1 Points Calculator API.
Includes error handling, rate limiting, logging, and request tracking.
"""

import time
import ipaddress
import logging
import uuid
import re
from datetime import datetime
from typing import Callable, Optional
from collections import defaultdict

from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from pydantic import ValidationError

from log_config import configure_logging, request_id_var
from metrics import rate_limit_rejections_total, record_error

# ============================================================================
# Logging
# ============================================================================

configure_logging()
logger = logging.getLogger("f1_api")


# ============================================================================
# Error Handling Middleware
# ============================================================================

class ErrorHandlerMiddleware(BaseHTTPMiddleware):
    """
    Centralized error handling middleware.
    Catches all exceptions and returns consistent error responses.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        try:
            response = await call_next(request)
            return response
        
        except ValidationError as e:
            # Pydantic validation errors
            logger.warning(f"Validation error: {e.errors()}")
            record_error(e, 422)
            return JSONResponse(
                status_code=422,
                content={
                    "error": "Validation Error",
                    "detail": e.errors(),
                    "status_code": 422,
                    "path": str(request.url.path),
                    "timestamp": datetime.utcnow().isoformat()
                }
            )
        
        except HTTPException as e:
            # FastAPI HTTP exceptions (pass through with additional context)
            logger.warning(f"HTTP exception: {e.status_code} - {e.detail}")
            record_error(e, e.status_code)
            return JSONResponse(
                status_code=e.status_code,
                content={
                    "error": "HTTP Error",
                    "detail": e.detail,
                    "status_code": e.status_code,
                    "path": str(request.url.path),
                    "timestamp": datetime.utcnow().isoformat()
                }
            )
        
        except ValueError as e:
            # Value errors (usually from validation)
            logger.warning(f"Value error: {str(e)}")
            record_error(e, 400)
            return JSONResponse(
                status_code=400,
                content={
                    "error": "Bad Request",
                    "detail": str(e),
                    "status_code": 400,
                    "path": str(request.url.path),
                    "timestamp": datetime.utcnow().isoformat()
                }
            )
        
        except Exception as e:
            # Unexpected errors - log full stack trace
            logger.exception(f"Unhandled exception: {str(e)}")
            record_error(e, 500)
            return JSONResponse(
                status_code=500,
                content={
                    "error": "Internal Server Error",
                    "detail": "An unexpected error occurred. Please try again later.",
                    "status_code": 500,
                    "path": str(request.url.path),
                    "timestamp": datetime.utcnow().isoformat()
                }
            )


# ============================================================================
# Request Logging Middleware
# ============================================================================

# An incoming X-Request-ID is reused (so an id from a load balancer or the
# browser follows the request through the logs) only if it looks like an id;
# anything else is replaced, so a client can't inject text into the logs.
_INCOMING_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _request_id_for(request: Request) -> str:
    incoming = request.headers.get("X-Request-ID", "")
    if _INCOMING_ID.match(incoming):
        return incoming
    # Cloud Run sends "TRACE_ID/SPAN_ID;o=1"; the trace id ties our lines to
    # the platform's own request log.
    trace = request.headers.get("X-Cloud-Trace-Context", "").split("/")[0]
    if _INCOMING_ID.match(trace):
        return trace
    return uuid.uuid4().hex[:12]


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Log one line per request, and tag every log line inside it with its id.

    The line carries method, path, status and duration as fields, so in Cloud
    Logging you can filter on e.g. ``jsonPayload.status>=500`` or sort by
    ``duration_ms`` instead of parsing message text.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = _request_id_for(request)
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status = 500  # if call_next raises, the error handler outside us answers 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Response-Time"] = f"{(time.perf_counter() - start) * 1000:.1f}ms"
            return response
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 1)
            level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
            # Static files and probes are noise at INFO; keep them at DEBUG.
            path = request.url.path
            if level == logging.INFO and (path.startswith("/static/") or path in ("/health", "/ready", "/live", "/metrics")):
                level = logging.DEBUG
            logger.log(level, f"{request.method} {path} {status} {duration_ms}ms", extra={
                "method": request.method,
                "path": path,
                "status": status,
                "duration_ms": duration_ms,
                "client": request.client.host if request.client else None,
            })
            request_id_var.reset(token)


# ============================================================================
# Rate Limiting Middleware
# ============================================================================

def _parse_trusted_proxies(raw: Optional[str]):
    """Parse TRUSTED_PROXIES into networks. Empty means trust nothing.

    Accepts single addresses and CIDR blocks, comma-separated, e.g.
    "10.0.0.0/8, 127.0.0.1". Anything unparseable is dropped with a warning
    rather than silently widening or narrowing what gets trusted.
    """
    networks = []
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            logger.warning("Ignoring unparseable TRUSTED_PROXIES entry: %r", entry)
    return networks


def _is_trusted(host: str, trusted_proxies) -> bool:
    if not trusted_proxies:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in trusted_proxies)


def resolve_client_id(request: Request, trusted_proxies) -> str:
    """Identify the client, trusting X-Forwarded-For only behind a known proxy.

    The header used to be honoured unconditionally, which makes the limiter
    decorative: any client sends a fresh value and gets a fresh bucket, so
    the thing meant to cap request rates could be stepped around with one
    header. Worse, a spoofed value is also the dictionary key, so an attacker
    could grow the two defaultdicts without bound.

    X-Forwarded-For is appended to by each hop, so the right-hand entries are
    the ones added by infrastructure you control. Walk it from the right,
    discard entries contributed by trusted proxies, and the first thing left
    is the furthest hop this deployment can actually vouch for. With no
    TRUSTED_PROXIES configured, nothing is trusted and only the real peer
    address is used.
    """
    peer = request.client.host if request.client else "unknown"
    if not _is_trusted(peer, trusted_proxies):
        return peer

    forwarded = request.headers.get("X-Forwarded-For", "")
    for candidate in reversed([entry.strip() for entry in forwarded.split(",") if entry.strip()]):
        if not _is_trusted(candidate, trusted_proxies):
            return candidate

    # Every hop in the chain was a trusted proxy, so there is no client
    # address to attribute this to beyond the proxy itself.
    return peer


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Simple in-memory rate limiting middleware.

    Two caveats worth knowing before relying on this in production:

    * Counters are per-process. Run four uvicorn workers and the effective limit
      is four times what is configured. Moving the buckets into Redis would fix
      it; Redis is an optional dependency here, so this has not been done.
    * The limiter is only as trustworthy as TRUSTED_PROXIES. Deployed behind a
      load balancer with that unset, every request appears to come from the load
      balancer and shares one bucket.
    """

    def __init__(
        self,
        app: FastAPI,
        requests_per_minute: int = 60,
        requests_per_hour: int = 1000,
        burst_limit: int = 10,
        trusted_proxies: Optional[str] = None,
    ):
        super().__init__(app)
        self.requests_per_minute = requests_per_minute
        self.requests_per_hour = requests_per_hour
        self.burst_limit = burst_limit
        self.trusted_proxies = _parse_trusted_proxies(trusted_proxies)

        # In-memory storage (use Redis in production)
        self.minute_requests: dict = defaultdict(list)
        self.hour_requests: dict = defaultdict(list)

    def _get_client_id(self, request: Request) -> str:
        return resolve_client_id(request, self.trusted_proxies)

    def _cleanup_old_requests(self, client_id: str, current_time: float):
        """Remove expired request timestamps."""
        minute_ago = current_time - 60
        hour_ago = current_time - 3600
        
        self.minute_requests[client_id] = [
            t for t in self.minute_requests[client_id] if t > minute_ago
        ]
        self.hour_requests[client_id] = [
            t for t in self.hour_requests[client_id] if t > hour_ago
        ]

    def _check_rate_limit(self, client_id: str) -> tuple[bool, Optional[str], Optional[int]]:
        """
        Check if request should be rate limited.
        Returns: (is_allowed, error_message, retry_after_seconds)
        """
        current_time = time.time()
        self._cleanup_old_requests(client_id, current_time)
        
        minute_count = len(self.minute_requests[client_id])
        hour_count = len(self.hour_requests[client_id])
        
        # Rejections are counted by *which* limit tripped, not by client -- a
        # per-client label would be attacker-controlled unbounded cardinality.

        # Check burst limit (requests in last second)
        recent = [t for t in self.minute_requests[client_id] if t > current_time - 1]
        if len(recent) >= self.burst_limit:
            rate_limit_rejections_total.labels(limit="burst").inc()
            return False, "Burst limit exceeded", 1

        # Check per-minute limit
        if minute_count >= self.requests_per_minute:
            oldest = min(self.minute_requests[client_id])
            retry_after = int(60 - (current_time - oldest)) + 1
            rate_limit_rejections_total.labels(limit="per_minute").inc()
            return False, "Rate limit exceeded (per minute)", retry_after

        # Check per-hour limit
        if hour_count >= self.requests_per_hour:
            oldest = min(self.hour_requests[client_id])
            retry_after = int(3600 - (current_time - oldest)) + 1
            rate_limit_rejections_total.labels(limit="per_hour").inc()
            return False, "Rate limit exceeded (per hour)", retry_after
        
        return True, None, None

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Skip rate limiting for health checks and static assets. A single page
        # load pulls a stylesheet and ~10 JS modules; counting those against the
        # burst limit rejected the page's own API calls on a cold load.
        if request.url.path in ["/health", "/ready", "/api/health"] or request.url.path.startswith("/static/"):
            return await call_next(request)
        
        client_id = self._get_client_id(request)
        current_time = time.time()
        
        is_allowed, error_msg, retry_after = self._check_rate_limit(client_id)
        
        if not is_allowed:
            logger.warning(
                f"Rate limit exceeded for {client_id}: {error_msg}",
                extra={"client": client_id, "limit": error_msg},
            )
            response = JSONResponse(
                status_code=429,
                content={
                    "error": "Too Many Requests",
                    "detail": error_msg,
                    "status_code": 429,
                    "retry_after": retry_after,
                    "timestamp": datetime.utcnow().isoformat()
                }
            )
            response.headers["Retry-After"] = str(retry_after)
            return response
        
        # Record request
        self.minute_requests[client_id].append(current_time)
        self.hour_requests[client_id].append(current_time)
        
        # Add rate limit headers to response
        response = await call_next(request)
        
        minute_remaining = self.requests_per_minute - len(self.minute_requests[client_id])
        response.headers["X-RateLimit-Limit"] = str(self.requests_per_minute)
        response.headers["X-RateLimit-Remaining"] = str(max(0, minute_remaining))
        response.headers["X-RateLimit-Reset"] = str(int(current_time) + 60)
        
        return response


# ============================================================================
# Security Headers Middleware
# ============================================================================

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all responses."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        
        # Security headers
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        
        # Content Security Policy (adjust as needed)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' cdn.plot.ly cdn.jsdelivr.net; "  # jsdelivr: Swagger UI at /api/docs
            "style-src 'self' 'unsafe-inline' fonts.googleapis.com cdn.jsdelivr.net; "
            "img-src 'self' data: blob:; "
            "font-src 'self' fonts.gstatic.com; "
            "connect-src 'self';"
        )
        
        return response


# ============================================================================
# Helper Functions
# ============================================================================

def add_middleware_stack(app: FastAPI, config: Optional[dict] = None):
    """
    Add all middleware to the FastAPI application.
    Order matters - middleware is executed in reverse order of addition.
    """
    config = config or {}
    
    # Add middleware in order (first added = last executed)
    
    # 1. Security headers (outermost)
    app.add_middleware(SecurityHeadersMiddleware)
    
    # 2. Rate limiting
    if config.get('enable_rate_limiting', True):
        app.add_middleware(
            RateLimitMiddleware,
            requests_per_minute=config.get('requests_per_minute', 60),
            requests_per_hour=config.get('requests_per_hour', 1000),
            burst_limit=config.get('burst_limit', 10),
            trusted_proxies=config.get('trusted_proxies'),
        )
    
    # 3. Request logging
    app.add_middleware(RequestLoggingMiddleware)
    
    # 4. Error handling (innermost - catches all errors)
    app.add_middleware(ErrorHandlerMiddleware)
    
    logger.info("Middleware stack initialized")


def get_logger(name: Optional[str] = None) -> logging.Logger:
    """The app's logger, or a named child of it (``f1_api.<name>``)."""
    return logger.getChild(name) if name else logger
