import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import app.core.network  # noqa: F401 - ensure IPv4 precedence on Windows
from app.api.auth import router as auth_router
from app.api.evaluations import router as evaluations_router
from app.api.evidence import router as evidence_router
from app.api.papers import router as papers_router
from app.api.projects import router as projects_router
from app.api.reports import router as reports_router
from app.api.research import router as research_router
from app.core.config import get_settings
from app.core.database import (
    check_database_connection,
    close_db_pool,
    init_db_pool,
)
from app.core.errors import ServiceUnavailableError, register_exception_handlers
from app.core.logging import setup_logging
from app.schemas.health import HealthResponse, ReadyResponse

logger = logging.getLogger("research_os.main")

_RATE_WINDOWS: dict[str, deque[float]] = defaultdict(deque)
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Manage application startup and shutdown lifecycles."""
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)
    logger.info(
        "Starting ResearchOS FastAPI service in %s mode on port %d...",
        settings.ENVIRONMENT,
        settings.effective_port,
    )

    try:
        await init_db_pool()
    except Exception as exc:
        logger.warning("Database pool initialization warning during startup: %s", exc)

    yield

    logger.info("Shutting down ResearchOS FastAPI service...")
    await close_db_pool()


app = FastAPI(
    title="ResearchOS API",
    description=(
        "Autonomous Multi-Agent Scientific Research & Evidence Intelligence Platform."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
)


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    """Enforce CSRF Origin validation, rate limiting, and defensive security headers."""
    cfg = get_settings()

    # 1. CSRF Origin validation for browser state-changing requests
    if request.method in _STATE_CHANGING_METHODS:
        origin = request.headers.get("origin")
        if origin:
            allowed_origins = set(cfg.CORS_ORIGINS) | {cfg.FRONTEND_URL, cfg.BACKEND_URL}
            if origin not in allowed_origins:
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={
                        "success": False,
                        "error": {
                            "code": "CSRF_ORIGIN_FORBIDDEN",
                            "message": "Untrusted request origin blocked by CSRF policy.",
                        },
                    },
                )

    # 2. Per-IP sliding window rate limiting (skip health/ready probes)
    path = request.url.path
    if path not in {"/health", "/ready", "/health/ready"}:
        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        win = _RATE_WINDOWS[client_ip]
        while win and (now - win[0]) > 60.0:
            win.popleft()
        if len(win) >= cfg.RATE_LIMIT_PER_MINUTE:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "success": False,
                    "error": {
                        "code": "RATE_LIMIT_EXCEEDED",
                        "message": "Too many requests. Please slow down.",
                    },
                },
            )
        win.append(now)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


# Attach centralized error handlers
register_exception_handlers(app)

# Mount API routes
app.include_router(auth_router, prefix="/api/v1")
app.include_router(projects_router)
app.include_router(papers_router)
app.include_router(evidence_router)
app.include_router(evaluations_router)
app.include_router(reports_router)
app.include_router(research_router)


@app.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    tags=["Health"],
)
async def health_check() -> HealthResponse:
    """Report the availability and liveness of the service."""
    return HealthResponse(status="ok", service="sciresearch-ai")


@app.get(
    "/ready",
    response_model=ReadyResponse,
    status_code=status.HTTP_200_OK,
    tags=["Health"],
)
@app.get(
    "/health/ready",
    response_model=ReadyResponse,
    status_code=status.HTTP_200_OK,
    tags=["Health"],
    include_in_schema=False,
)
async def readiness_check() -> ReadyResponse:
    """Verify that external dependencies (PostgreSQL database) are reachable."""
    try:
        is_connected = await check_database_connection()
        if not is_connected:
            raise ServiceUnavailableError(
                message="The database is not responding",
                code="DATABASE_UNAVAILABLE",
            )
        return ReadyResponse(status="ready", database="connected")
    except Exception as exc:
        logger.error("Readiness probe database error: %s", exc)
        raise ServiceUnavailableError(
            message="The database is unavailable",
            code="DATABASE_UNAVAILABLE",
        ) from exc
