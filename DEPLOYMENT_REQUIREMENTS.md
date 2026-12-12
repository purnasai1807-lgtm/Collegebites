# CollegeBites Deployment Requirements

## Required environment variables

Set deployment-specific values rather than committing secrets:

- `DATABASE_URL`: Neon pooled endpoint
- `DATABASE_URL_UNPOOLED`: optional migration/direct endpoint
- `REDIS_URL`: shared Redis/Upstash/Vercel KV URL
- `SECRET_KEY`
- `QR_SIGNING_SECRET`
- `CRON_SECRET`
- `RAZORPAY_KEY_ID`
- `RAZORPAY_KEY_SECRET`
- `RAZORPAY_WEBHOOK_SECRET`
- `ENVIRONMENT=production`
- `RAZORPAY_TEST_MODE=false`

## Infrastructure checks

1. Verify Neon transaction-pool connection limits and actual compute capacity.
2. Verify Redis shared connection and request limits.
3. Confirm Vercel region placement is close to the database and Redis regions.
4. Configure a migration connection that stays within Neon limits.
5. Enable CDN caching for public read-only endpoints.
6. Disable WebSocket/SSE only if the platform does not support it; retain fallback polling.
7. Run migrations before traffic.
8. Use production monitoring for DB pool, Redis errors, API P95/P99 and payment failures.

## Migrations

Run Alembic migrations in a one-off deployment step, not concurrently from every serverless instance.

## Free-tier caution

Neon, Redis, Vercel and Razorpay limits must be checked before traffic. Existing free/starter limits may prevent a 2,000-user target even if local k6 passes.
