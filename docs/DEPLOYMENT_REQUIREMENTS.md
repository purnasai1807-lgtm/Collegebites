# CollegeBites Deployment Requirements

Set `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `REDIS_URL`, `SECRET_KEY`, `QR_SIGNING_SECRET`, `CRON_SECRET`, live Razorpay credentials and `ENVIRONMENT=production`.

Run Alembic upgrade before traffic, use Neon pooled endpoints, keep instance pool limits inside Neon's actual plan limit, configure Redis, place services near each other and monitor pool/Redis/API/payment metrics.
