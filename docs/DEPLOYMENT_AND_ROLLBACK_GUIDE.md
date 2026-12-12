# Deployment and Rollback Guide

## Deploy

1. Configure production secrets and Razorpay live credentials.
2. Run `alembic upgrade head` from an isolated migration connection.
3. Deploy backend.
4. Deploy Vite PWA.
5. Deploy Android build through the existing Expo/EAS process.
6. Run health/readiness checks.
7. Register only approved printers.
8. Run smoke tests and isolated k6 read-only tests.

## Rollback

1. Stop traffic or revert frontend/backend deployment.
2. Do not downgrade a database migration that would remove receipt or journal records.
3. Keep confirmed order/payment/print tables intact.
4. Restore application revision first and assess migration compatibility.
5. If migration `7a8b9c0d1e2f` must be reversed, run targeted migration downgrade only in an isolated recovery window.
