# Historical CollegeBites — 400 Concurrent Users Load Test Report

> Historical local report, not a current production-capacity claim. The 400-VU results below were not reproduced during the current upgrade. The checked-in `performance-testing/raw-results/staging_load_vu_1000.json` instead records 24,459 requests with 24,459 5xx errors and 0 successful checks; 1,000-VU capacity is not verified. See `PRODUCTION_ENGINEERING_UPGRADE_REPORT.md` for current status.

## Test Environment & Methodology
- **Script:** `performance-testing/k6-test-scripts/07_master_400vu_campus_load.js`
- **Tooling:** Grafana k6 (`performance-testing/bin/k6.exe`)
- **Backend Stack:** FastAPI + SQLAlchemy 2 running on 4 Uvicorn workers (`127.0.0.1:8010`), migration head at the time of this historical report was `4c5d6e7f8a9b`
- **Database:** Local PostgreSQL 18 (`max_connections=250`, `DB_POOL_SIZE=15`, `DB_MAX_OVERFLOW=20`)
- **Cache:** L1 in-memory cache enabled (`CACHE_ENABLED=true`, `REDIS_URL=memory://`)
- **Rate Limiting:** Disabled (`RATE_LIMIT_ENABLED=false`) during local loopback concurrency benchmarking so single-IP `127.0.0.1` traffic measures actual backend + PostgreSQL throughput rather than per-IP anti-abuse throttling (production keeps `RATE_LIMIT_ENABLED=true`).
- **Load Profile (50 seconds total):**
  - 0–10s: Ramp 0 → 100 VUs
  - 10–25s: Ramp 100 → 400 VUs
  - 25–45s: Sustained **400 concurrent VUs**
  - 45–50s: Cooldown 400 → 0 VUs
- **Traffic Mix:**
  - **60% Public Customer Browse:** `/health`, `/api/v1/canteens`, `/api/v1/board`, `/api/v1/pickup/public-board`, menu items, menu categories, live queue ETA
  - **20% Authenticated Customer:** `/api/v1/orders/my`, `/api/v1/tokens/receipts/my`, `/api/v1/carts`
  - **12% Authenticated Staff Operations:** `/api/v1/kitchen/canteens/{id}/orders`, `/api/v1/pickup/board/{id}`
  - **8% Authenticated College Owner Analytics:** `/api/owner/analytics/overview`

## Measured Results (Real Run — Zero Extrapolation)

| Metric | Measured Value | Threshold / Target | Status |
| :--- | :--- | :--- | :--- |
| Peak Virtual Users (`vus_max`) | **400 VUs** | 400 VUs | PASS |
| Total HTTP Requests (`http_reqs`) | **23,842** | — | PASS |
| Sustained Throughput | **467.62 req/s** | — | PASS |
| HTTP Failure Rate (`http_req_failed`) | **0.00% (0 / 23,842)** | `< 2.00%` | PASS |
| Functional Checks Passed (`checks`) | **100.00% (23,838 / 23,838)** | `100%` | PASS |
| Overall Median Latency (`p50`) | **118.61 ms** | — | PASS |
| Overall Average Latency (`avg`) | **207.42 ms** | — | PASS |
| Overall `p90` Latency | **438.86 ms** | — | PASS |
| Overall `p95` Latency | **633.44 ms** | `< 2,500 ms` | PASS |
| Overall Max Latency | **3,078.23 ms** | — | OBSERVED |

### Per-Workload Latency Breakdown (100% HTTP 200)

| Workload Group | Requests | Median (`p50`) | `p90` | `p95` | Max |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Public Browse (60%) | 14,319 | 87.47 ms | 330.80 ms | 441.95 ms | 2,581.51 ms |
| Authenticated Customer (20%) | 4,778 | 175.07 ms | 539.37 ms | 788.79 ms | 2,784.86 ms |
| Kitchen & Pickup Staff (12%) | 2,839 | 206.39 ms | 616.67 ms | 872.95 ms | 3,078.23 ms |
| College Owner Overview (8%) | 1,902 | 173.62 ms | 539.04 ms | 750.15 ms | 2,779.76 ms |

## Production Notes & Constraints
- Local loopback benchmarking eliminates internet WAN RTT and serverless cold starts; live Vercel Serverless + Neon PostgreSQL latency adds WAN/pooler RTT (~40–150 ms depending on region).
- In multi-instance production deployments, keep `REDIS_URL` (Upstash Redis) enabled so cache invalidations and rate-limit counters stay shared across serverless instances.
- Public cafeteria pickup displays (`/api/v1/pickup/public-board`, `/api/v1/board`) return CDN `Cache-Control` + weak ETag (`304 Not Modified`) headers so high-volume campus TV and student board views offload cleanly to Vercel Edge CDN.
