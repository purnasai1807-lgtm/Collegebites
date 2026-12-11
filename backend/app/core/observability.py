from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from collections import defaultdict, deque
from typing import Any
from uuid import uuid4

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.logging import request_id_ctx

perf_logger = logging.getLogger("collegebites.perf")


class RequestObservabilityMiddleware:
    """ASGI correlation IDs, response timings, and bounded request metrics."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        path = scope.get("path") or ""
        method = scope.get("method") or "GET"
        is_stream = "/realtime/" in path or path.endswith("/stream")
        incoming_rid = None
        incoming_headers: list[tuple[bytes, bytes]] = scope.get("headers", [])
        for key, value in incoming_headers:
            if key.lower() == b"x-request-id":
                raw = value.decode("ascii", errors="ignore").strip()
                if raw and len(raw) <= 64:
                    incoming_rid = raw
                break
        request_id = incoming_rid or uuid4().hex[:16]
        scope.setdefault("state", {})["request_id"] = request_id
        rid_token = request_id_ctx.set(request_id)
        response_started = False
        status_code = 200

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message.get("status", 200))
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                original_headers: list[tuple[bytes, bytes]] = message.get("headers") or []
                headers = [
                    (key, value)
                    for key, value in original_headers
                    if key.lower() not in (b"x-request-id", b"x-response-time-ms")
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                headers.append((b"x-response-time-ms", f"{elapsed_ms:.2f}".encode("ascii")))
                route = scope.get("route")
                route_template = getattr(route, "path", "unmatched")
                request_metrics.record(method, route_template, status_code, elapsed_ms)
                message = {**message, "headers": headers}
            await send(message)

        try:
            if is_stream or settings.REQUEST_TIMEOUT_SECONDS <= 0:
                await self.app(scope, receive, send_wrapper)
            else:
                await asyncio.wait_for(
                    self.app(scope, receive, send_wrapper),
                    timeout=settings.REQUEST_TIMEOUT_SECONDS,
                )
        except asyncio.TimeoutError:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            perf_logger.error("Request timed out [req=%s] after %.1fms: %s %s", request_id, elapsed_ms, method, path)
            if not response_started:
                route = scope.get("route")
                route_template = getattr(route, "path", "unmatched")
                request_metrics.record(method, route_template, 504, elapsed_ms)
                resp = JSONResponse(
                    status_code=504,
                    content={
                        "detail": "Request timed out while processing. Please retry shortly.",
                        "request_id": request_id,
                    },
                    headers={"X-Request-ID": request_id},
                )
                await resp(scope, receive, send)
            return
        finally:
            request_id_ctx.reset(rid_token)

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if elapsed_ms >= 500.0 and not is_stream:
            perf_logger.warning(
                "Slow request [req=%s] %.1fms %s %s -> %s",
                request_id,
                elapsed_ms,
                method,
                path,
                status_code,
            )


class RequestMetrics:
    """Bounded, process-local rolling API latency and error metrics."""

    def __init__(self, *, window_seconds: int = 900, max_samples: int = 5000) -> None:
        self.window_seconds = max(1, window_seconds)
        self._samples: deque[tuple[float, str, str, int, float]] = deque(maxlen=max(1, max_samples))
        self._lock = threading.Lock()

    def record(
        self,
        method: str,
        route: str,
        status_code: int,
        duration_ms: float,
        *,
        observed_at: float | None = None,
    ) -> None:
        route_label = route if route.startswith("/") and len(route) <= 200 else "unmatched"
        sample = (
            time.monotonic() if observed_at is None else observed_at,
            method.upper(),
            route_label,
            int(status_code),
            max(0.0, float(duration_ms)),
        )
        with self._lock:
            self._samples.append(sample)

    @staticmethod
    def _percentile(values: list[float], percentile: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        index = max(0, math.ceil(percentile * len(ordered)) - 1)
        return round(ordered[index], 2)

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        current_time = time.monotonic() if now is None else now
        cutoff = current_time - self.window_seconds
        with self._lock:
            while self._samples and self._samples[0][0] < cutoff:
                self._samples.popleft()
            samples = list(self._samples)

        durations = [sample[4] for sample in samples]
        client_errors = sum(400 <= sample[3] < 500 for sample in samples)
        server_errors = sum(sample[3] >= 500 for sample in samples)
        by_route: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for _, method, route, status_code, duration_ms in samples:
            by_route[f"{method} {route}"].append((status_code, duration_ms))

        routes: list[dict[str, str | int | float]] = []
        for route, route_samples in by_route.items():
            route_durations = [sample[1] for sample in route_samples]
            routes.append(
                {
                    "route": route,
                    "request_count": len(route_samples),
                    "error_count": sum(sample[0] >= 400 for sample in route_samples),
                    "p95_ms": self._percentile(route_durations, 0.95),
                    "p99_ms": self._percentile(route_durations, 0.99),
                }
            )
        routes.sort(key=lambda item: (-int(item["request_count"]), str(item["route"])))

        request_count = len(samples)
        error_count = client_errors + server_errors
        return {
            "window_seconds": self.window_seconds,
            "sample_count": request_count,
            "request_count": request_count,
            "error_count": error_count,
            "client_error_count": client_errors,
            "server_error_count": server_errors,
            "error_rate_percent": round(error_count / request_count * 100, 2) if request_count else 0.0,
            "p50_ms": self._percentile(durations, 0.50),
            "p95_ms": self._percentile(durations, 0.95),
            "p99_ms": self._percentile(durations, 0.99),
            "routes": routes,
        }


request_metrics = RequestMetrics()
