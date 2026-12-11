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
from app.core.cache import cache_manager
from app.core.config import settings
from app.core.database import SessionLocal, dispose_engine, engine, get_pool_stats, is_serverless_runtime
from app.core.schema_sync import ensure_production_schema, verify_production_schema
from app.core.logging import setup_logging
from app.core.observability import RequestObservabilityMiddleware
from app.core.rate_limit import PureASGIRateLimitMiddleware, limiter
from app.core.redis_client import get_redis_health_status
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.websockets import ws_manager

setup_logging()
perf_logger = logging.getLogger("collegebites.perf")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ws_manager.set_loop(asyncio.get_running_loop())
    if not os.environ.get("PYTEST_CURRENT_TEST") and settings.ENVIRONMENT.lower() != "test":
        settings.validate_production_secrets()
        serverless = is_serverless_runtime()
        if serverless:
            verify_production_schema(engine)
        else:
            try:
                ensure_production_schema(engine)
            except Exception as exc:
                perf_logger.warning("Startup schema synchronization failed: %s", exc)

        if not serverless:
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
        limiter_tok = anyio.to_thread.current_default_thread_limiter()
        limiter_tok.total_tokens = max(40, int(settings.ANYIO_THREADPOOL_TOKENS))
    except Exception:
        pass
    yield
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

    # Vercel Edge automatically applies Brotli/GZip compression; skip duplicate Python CPU compression on Vercel.
    if not os.environ.get("VERCEL"):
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
            "X-Cron-Secret",
        ],
        expose_headers=["X-Request-ID", "X-Response-Time-Ms", "ETag", "Content-Disposition"],
    )

    app.include_router(api_router, prefix=settings.API_PREFIX)
    app.include_router(owner_router)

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
