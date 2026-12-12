# CollegeBites Performance Audit

## Scope

Audit performed from the repository implementation for the React/Vite web client, FastAPI backend, PostgreSQL/Neon schema and pools, Redis cache, realtime displays, owner analytics, payments, and existing k6 suite.

## Findings

| Severity | Finding | Evidence | Proposed/implemented response |
|---|---|---|---|
| Medium | Public board still must be verified under real CDN and PostgreSQL conditions | Public board uses ETag/CDN cache and Redis-backed board cache paths exist; no 2,000-VU production run is recorded | Keep read-only public board test, do not overload production |
| Medium | Menu search requests can overlap while filters change | Menu list supports debounced search and React Query cancellation support is now passed to Axios; list caching exists | Signal-cancel obsolete menu requests |
| Medium | Cache stampede risk in a cold cache | Cache-aside existed, but `get_or_set_json` did not coalesce loader work | Added bounded per-process single-flight futures |
| Medium | Food catalog images may not consistently lazy-load | Menu cards included `<img>` tags without a consistent loading policy | Added lazy/async decoding to list and recommendation images |
| Low | Monitoring is process-local and does not aggregate across instances | Request metrics and pool stats are available, but are not persisted/exported | Export to an external metrics service before production capacity claims |
| Low | Load report values are historical and must not be presented as current verification | Existing report describes older 400/1,000-VU work | Updated scripts and reports identify test conditions and actual results only |

## Existing protections confirmed

- Neon/PgBouncer-aware pooled SQLAlchemy configuration in [backend/app/core/database.py](backend/app/core/database.py).
- Serverless NullPool or small bounded QueuePool configuration.
- Statement timeout and pool-pre-ping protection.
- Composite order, payment, menu, notification, cart and analytics indexes.
- Idempotency key uniqueness on orders.
- Database row locking for pickup slots and order transitions.
- Razorpay server-side signature and amount verification paths.
- ETag/CDN and Redis cache-aside for menus and public board.
- SSE/WebSocket realtime fallback and event deduplication on the frontend.
- Redis and L1 cache degradation to database reads.
- Request IDs, latency metrics, slow-request logs and 504 request timeout handling.

## No problem assumed without evidence

No claim is made here that 2,000 users are supported. Current evidence does not include a successful isolated 2,000-VU mixed-workload run.
