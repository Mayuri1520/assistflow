import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.asyncio import Redis
from sqlalchemy import func, select, text
from starlette.middleware.base import RequestResponseEndpoint

from api.v1.auth import router as auth_router
from api.v1.events import router as events_router
from api.v1.kb import router as kb_router
from api.v1.tickets import router as tickets_router
from app.db.models import OutboxEvent
from app.db.session import dispose_engine, get_session_factory
from core.config import get_settings
from core.exceptions import AppError
from core.logging import configure_logging, request_id_var
from core.metrics import http_request_duration_seconds, outbox_pending_events

logger = logging.getLogger("assistflow.http")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(service_name=settings.service_name, level=settings.log_level)
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=False)
    try:
        yield
    finally:
        await app.state.redis.aclose()
        await dispose_engine()


app = FastAPI(
    title="AssistFlow API",
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def request_context_middleware(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    token = request_id_var.set(req_id)
    start = time.perf_counter()
    status_code = 500
    try:
        response: Response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = req_id
        return response
    finally:
        duration = time.perf_counter() - start
        if request.url.path != "/health/live":
            logger.info(
                "%s %s -> %d (%.1fms)",
                request.method,
                request.url.path,
                status_code,
                duration * 1000,
            )
        http_request_duration_seconds.labels(
            method=request.method,
            path=request.url.path,
            status=str(status_code),
        ).observe(duration)
        request_id_var.reset(token)


def _error_response(
    status_code: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    req_id = request_id_var.get() or str(uuid.uuid4())
    resp_headers = {"X-Request-ID": req_id}
    if headers:
        resp_headers.update(headers)
    return JSONResponse(
        status_code=status_code,
        headers=resp_headers,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": req_id,
            }
        },
    )


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    logger.warning(
        "AppError on %s %s: %s (%s)",
        request.method,
        request.url.path,
        exc.code,
        exc.message,
    )
    return _error_response(exc.status_code, exc.code, exc.message, headers=exc.headers)


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    return _error_response(exc.status_code, f"HTTP_{exc.status_code}", str(exc.detail))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    return _error_response(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        "VALIDATION_ERROR",
        "; ".join(err.get("msg", "Invalid input") for err in exc.errors()),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
    return _error_response(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "INTERNAL_SERVER_ERROR",
        "An unexpected error occurred",
    )


@app.get("/health/live", tags=["health"])
async def health_live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
async def health_ready(request: Request) -> JSONResponse:
    try:
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(text("SELECT 1"))
        await request.app.state.redis.ping()
        return JSONResponse(status_code=200, content={"status": "ready"})
    except Exception:
        return _error_response(503, "SERVICE_UNAVAILABLE", "Dependencies not ready")


@app.get("/metrics", tags=["observability"])
async def metrics() -> PlainTextResponse:
    try:
        factory = get_session_factory()
        async with factory() as session:
            pending = (
                await session.execute(
                    select(func.count(OutboxEvent.id)).where(OutboxEvent.published_at.is_(None))
                )
            ).scalar_one()
            outbox_pending_events.set(pending)
    except Exception:
        pass
    return PlainTextResponse(
        content=generate_latest().decode("utf-8"), media_type=CONTENT_TYPE_LATEST
    )


app.include_router(auth_router)
app.include_router(tickets_router)
app.include_router(kb_router)
app.include_router(events_router)
