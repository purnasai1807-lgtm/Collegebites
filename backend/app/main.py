import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import anyio
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
try:
    import orjson  # noqa: F401
    from fastapi.responses import ORJSONResponse as _DefaultJSONResponse
except Exception:  # pragma: no cover
    _DefaultJSONResponse = JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text

from app.api.owner.routes import router as owner_router
from app.api.router import api_router
from app.payments.routes.custom_qr_routes import custom_qr_webhook_router
from app.core.cache import cache_manager
from app.core.config import settings
from app.core.database import SessionLocal, dispose_engine, engine, get_pool_stats, is_serverless_runtime
from app.core.schema_sync import ensure_production_schema, verify_production_schema
from app.core.logging import redact_secrets_in_text, request_id_ctx, setup_logging
from app.core.observability import RequestObservabilityMiddleware
from app.core.rate_limit import PureASGIRateLimitMiddleware, limiter
from app.core.redis_client import get_redis_health_status
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.websockets import ws_manager

setup_logging()
perf_logger = logging.getLogger("collegebites.perf")


async def _background_print_recovery_loop(stop_event: asyncio.Event) -> None:
    """Continuously recover stale printing jobs and retry eligible network print jobs with exponential backoff."""
    interval = max(5, int(settings.PRINT_WORKER_INTERVAL_SECONDS))
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            break
        except asyncio.TimeoutError:
            pass
        try:
            def _tick() -> dict[str, int]:
                from app.services.receipt_service import process_retryable_network_print_jobs
                from app.services.stock_reservation_service import (
                    release_expired_stock_reservations,
                    retry_failed_refunds,
                )

                with SessionLocal() as worker_db:
                    res = process_retryable_network_print_jobs(worker_db)
                    worker_db.commit()
                    try:
                        release_expired_stock_reservations(worker_db, check_gateway=True)
                        retry_failed_refunds(worker_db)
                    except Exception as sr_exc:
                        perf_logger.warning("Stock reservation / refund recovery tick failed: %s", sr_exc)
                    return res

            stats = await anyio.to_thread.run_sync(_tick)
            if stats.get("completed") or stats.get("recovered_retry") or stats.get("marked_interrupted") or stats.get("marked_uncertain"):
                perf_logger.info("Background print recovery worker processed: %s", stats)
        except Exception as exc:
            perf_logger.warning("Background print recovery worker tick failed: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ws_manager.set_loop(asyncio.get_running_loop())
    print_worker_stop = asyncio.Event()
    print_worker_task: asyncio.Task | None = None
    startup_bg_task: asyncio.Task | None = None
    if not os.environ.get("PYTEST_CURRENT_TEST") and settings.ENVIRONMENT.lower() != "test":
        settings.validate_production_secrets()
        serverless = is_serverless_runtime()
        is_render = bool(os.environ.get("RENDER"))

        def _run_startup_sync_and_recovery() -> None:
            try:
                ensure_production_schema(engine)
            except Exception as exc:
                perf_logger.warning("Startup schema check/sync failed: %s", exc)
            try:
                from app.services.event_engine_service import recover_and_process_events

                with SessionLocal() as recovery_db:
                    rec = recover_and_process_events(
                        recovery_db,
                        limit=15,
                        stale_lock_seconds=120,
                        worker_id="startup_recovery",
                        prune_processed_days=None,
                    )
                    if rec.get("recovered_stale_locks") or rec.get("claimed_count"):
                        perf_logger.info("Startup automation recovery completed: %s", rec)
            except Exception as exc:
                perf_logger.warning("Startup automation recovery skipped: %s", exc)
            try:
                from app.services.receipt_service import process_retryable_network_print_jobs

                with SessionLocal() as print_db:
                    prec = process_retryable_network_print_jobs(print_db)
                    print_db.commit()
                    if prec.get("completed") or prec.get("recovered_retry") or prec.get("marked_interrupted") or prec.get("marked_uncertain"):
                        perf_logger.info("Startup print queue recovery completed: %s", prec)
            except Exception as exc:
                perf_logger.warning("Startup print queue recovery skipped: %s", exc)
            try:
                from app.services.stock_reservation_service import (
                    release_expired_stock_reservations,
                    retry_failed_refunds,
                )

                with SessionLocal() as sr_db:
                    sr_res = release_expired_stock_reservations(sr_db, check_gateway=True)
                    rf_res = retry_failed_refunds(sr_db)
                    if sr_res.get("expired_released") or rf_res.get("checked"):
                        perf_logger.info("Startup stock/refund recovery: reservations=%s refunds=%s", sr_res, rf_res)
            except Exception as exc:
                perf_logger.warning("Startup stock/refund recovery skipped: %s", exc)

        if serverless:
            verify_production_schema(engine)
        elif is_render:
            # Bind $PORT immediately on Render so /health passes fast while DB checks run in background.
            startup_bg_task = asyncio.create_task(anyio.to_thread.run_sync(_run_startup_sync_and_recovery))
            print_worker_task = asyncio.create_task(_background_print_recovery_loop(print_worker_stop))
        else:
            _run_startup_sync_and_recovery()
            print_worker_task = asyncio.create_task(_background_print_recovery_loop(print_worker_stop))
    try:
        limiter_tok = anyio.to_thread.current_default_thread_limiter()
        limiter_tok.total_tokens = max(40, int(settings.ANYIO_THREADPOOL_TOKENS))
    except Exception:
        pass
    try:
        yield
    finally:
        print_worker_stop.set()
        for bg_task in (startup_bg_task, print_worker_task):
            if bg_task is not None:
                bg_task.cancel()
                try:
                    await bg_task
                except asyncio.CancelledError:
                    pass
        dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(
        title="CollegeBites API",
        version="1.0.0",
        description="Complete Smart College Canteen Management, Food Ordering, Payment, QR Token & Operations Platform",
        lifespan=lifespan,
        default_response_class=_DefaultJSONResponse,
    )
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    @app.exception_handler(Exception)
    async def _safe_unhandled_exception_handler(_request, exc: Exception):
        rid = request_id_ctx.get()
        perf_logger.error(
            "Unhandled server exception [req=%s] %s: %s",
            rid,
            type(exc).__name__,
            redact_secrets_in_text(str(exc)),
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": rid},
            headers={"Cache-Control": "private, no-store", "X-Request-ID": rid},
        )

    # Vercel Edge automatically applies Brotli/GZip compression; skip duplicate Python CPU compression on Vercel.
    # Cloudflare compresses at the edge too, and GZip here would buffer SSE streams.
    if not (os.environ.get("VERCEL") or os.environ.get("CLOUDFLARE")):
        app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(PureASGIRateLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestObservabilityMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "Origin",
            "Cache-Control",
            "If-None-Match",
            "X-Requested-With",
            "X-Request-ID",
            "X-Guest-Session-ID",
            "X-Guest-Order-Token",
            "X-Idempotency-Key",
            "X-Print-Agent-Id",
            "X-Print-Agent-Token",
            "X-Razorpay-Signature",
            "X-Custom-QR-Signature",
            "X-Webhook-Signature",
            "X-Cron-Secret",
        ],
        expose_headers=["X-Request-ID", "X-Response-Time-Ms", "ETag", "Content-Disposition"],
    )

    app.include_router(api_router, prefix=settings.API_PREFIX)
    app.include_router(owner_router)
    app.include_router(custom_qr_webhook_router)

    @app.get("/health", tags=["Health"])
    def health(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {
            "status": "ok",
            "service": settings.APP_NAME,
            "environment": settings.ENVIRONMENT,
            "server_time": datetime.now(timezone.utc).isoformat(),
        }

    @app.get("/health/ready", tags=["Health"])
    def health_ready(response: Response):
        response.headers["Cache-Control"] = "no-store"
        db_ok = True
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
        redis_status = get_redis_health_status()
        status_code = 200 if db_ok else 503
        payload = {
            "status": "ready" if db_ok and redis_status == "connected" else "degraded",
            "database": "connected" if db_ok else "error",
            "redis": redis_status,
            "db_pool": get_pool_stats(),
            "cache": cache_manager.get_stats(),
            "server_time": datetime.now(timezone.utc).isoformat(),
        }
        if status_code != 200:
            return JSONResponse(status_code=status_code, content=payload)
        return payload

    return app


app = create_app()
