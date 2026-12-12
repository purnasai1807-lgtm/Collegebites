# CollegeBites Performance Audit

## Scope
React/Vite web, Expo Android, FastAPI, PostgreSQL/Neon, Redis, realtime, printing and k6 suite.

## Findings

| Severity | Finding | Evidence | Response |
|---|---|---|---|
| Medium | Public-board capacity depends on CDN, Redis and PostgreSQL telemetry | ETag/CDN and cache paths exist; no verified 2,000-VU mixed run | Read-only staging capacity script added |
| Medium | Cold-cache misses can stampede | Cache-aside existed; `get_or_set_json` had no in-process coalescing | Single-flight cache loading added |
| Medium | Menu filter changes could overlap | React Query plus debounced search existed | Axios cancellation signal passed from menu query |
| Medium | Catalog images need consistent lazy-loading | Menu images lacked loading hints | Lazy loading and async decoding added |
| Low | Instance-local metrics are not a distributed dashboard | Existing request metrics are process-local | External metrics integration remains deployment work |

## Existing protections confirmed

- Neon/PgBouncer-aware pooling.
- Statement timeout and pool pre-ping.
- Composite database indexes.
- Redis cache-aside and invalidation.
- Razorpay server-side verification.
- Idempotent print/reconciliation/order operations.

No 2,000-user guarantee is made without infrastructure and real mixed-load evidence.
