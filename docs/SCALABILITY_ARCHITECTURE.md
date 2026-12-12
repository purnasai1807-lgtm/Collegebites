# CollegeBites Scalability Architecture

## Request path

Vercel or another HTTPS edge terminates the frontend and routes `/api` to the FastAPI application. FastAPI uses a bounded SQLAlchemy pool, Neon pooled PostgreSQL, Redis cache-aside and SSE/WebSocket realtime channels.

## Database

- Use the Neon transaction-pooled `-pooler` URL for application traffic.
- Keep serverless instances to small bounded pools.
- Keep `DB_SERVERLESS_NULLPOOL=false` unless measured and Neon limits require it.
- Do not total all instance pool limits beyond the Neon plan connection ceiling.
- Use database statement timeouts and `with_for_update(skip_locked=True)` for queue/slot cleanup.

## Cache

- Redis is a cache, never an order/payment authority.
- L1 cache is bounded and process-local.
- Redis namespace versioning performs O(1) invalidation.
- Cache misses coalesce concurrent loader work inside a process.
- If Redis is unavailable, reads fall back to PostgreSQL and payment/order operations remain database-authoritative.

## Orders and payments

The order and payment path preserves:

- Database idempotency uniqueness.
- Backend recalculation of exact item totals.
- Razorpay-only online checkout.
- Server-side HMAC/signature verification.
- Payment amount matching.
- Atomic pickup counter/token/Qr workflows.
- 30-minute pickup QR validity with explicit staff delay extensions.

## Realtime

Kitchen, pickup and board clients use SSE/WebSocket push with reconnect and polling fallback. Event fingerprint deduplication prevents duplicate refreshes.

## Scale ceiling

The verified ceiling is the lower limit of application concurrency, database connections, Redis throughput, CDN capacity and payment-provider limits. A 2,000-VU result requires all components to be measured together.
