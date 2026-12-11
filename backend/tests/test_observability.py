import asyncio
from unittest.mock import patch

import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.observability import RequestMetrics
from app.core.observability import RequestObservabilityMiddleware, request_metrics
from app.core.redis_client import RedisManager


def test_request_metrics_reports_windowed_latency_and_error_rates():
    metrics = RequestMetrics(window_seconds=60, max_samples=4)
    metrics.record("get", "/health", 200, 10, observed_at=10)
    metrics.record("get", "/health", 500, 100, observed_at=20)
    metrics.record("post", "/api/v1/orders", 400, 30, observed_at=30)

    snapshot = metrics.snapshot(now=30)

    assert snapshot["request_count"] == 3
    assert snapshot["client_error_count"] == 1
    assert snapshot["server_error_count"] == 1
    assert snapshot["error_rate_percent"] == 66.67
    assert snapshot["p50_ms"] == 30
    assert snapshot["p95_ms"] == 100
    assert snapshot["p99_ms"] == 100
    assert snapshot["routes"][0]["route"] == "GET /health"

    expired = metrics.snapshot(now=100)
    assert expired["request_count"] == 0
    assert expired["error_rate_percent"] == 0


def test_request_metrics_bounds_samples_and_limits_route_label_size():
    metrics = RequestMetrics(window_seconds=60, max_samples=2)
    metrics.record("get", "/users/{user_id}", 200, 5, observed_at=1)
    metrics.record("get", "/health", 200, 10, observed_at=2)
    metrics.record("get", "/" + ("x" * 201), 200, 15, observed_at=3)

    snapshot = metrics.snapshot(now=3)

    assert snapshot["request_count"] == 2
    assert [route["route"] for route in snapshot["routes"]] == ["GET /health", "GET unmatched"]


def test_memory_redis_is_reported_as_fallback():
    manager = RedisManager("memory://")

    assert manager.health_status() == "fallback"


def test_development_redis_outage_is_reported_as_fallback():
    class BrokenRedis:
        def ping(self):
            raise redis.exceptions.ConnectionError("Redis unavailable")

    with patch("app.core.redis_client.redis.from_url", return_value=BrokenRedis()):
        manager = RedisManager("redis://redis.invalid:6379/0")

    assert manager.health_status() == "fallback"


def test_configured_external_redis_outage_is_reported_as_error():
    class BrokenRedis:
        def ping(self):
            raise redis.exceptions.ConnectionError("Redis unavailable")

    manager = RedisManager("redis://redis.example:6379/0")
    with patch.object(manager, "get_client", return_value=BrokenRedis()):
        assert manager.health_status() == "error"


def test_request_middleware_records_route_template_and_response_time():
    app = FastAPI()
    app.add_middleware(RequestObservabilityMiddleware)

    @app.get("/probe/{probe_id}")
    def probe(probe_id: str):
        return {"probe_id": probe_id}

    before = request_metrics.snapshot()["request_count"]
    with TestClient(app) as client:
        response = client.get("/probe/private-value")

    assert response.status_code == 200
    assert float(response.headers["x-response-time-ms"]) >= 0
    snapshot = request_metrics.snapshot()
    assert snapshot["request_count"] == before + 1
    assert any(route["route"] == "GET /probe/{probe_id}" for route in snapshot["routes"])


def test_request_timeout_is_counted_as_a_server_error():
    app = FastAPI()

    @app.get("/slow")
    async def slow():
        await asyncio.sleep(0.1)
        return {"ok": True}

    app.add_middleware(RequestObservabilityMiddleware)
    before = request_metrics.snapshot()["server_error_count"]
    with patch("app.core.observability.settings.REQUEST_TIMEOUT_SECONDS", 0.01):
        with TestClient(app) as client:
            response = client.get("/slow")

    assert response.status_code == 504
    assert request_metrics.snapshot()["server_error_count"] == before + 1
