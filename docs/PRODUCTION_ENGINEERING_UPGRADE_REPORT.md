# Production Engineering Upgrade — Readiness and Validation

## Summary

This update reduces avoidable mobile API traffic and launch latency, prevents serverless cold starts from mutating the production database or replaying recovery work, and rejects incomplete production payment/cron configuration. Local targeted checks passed. This is not a production deployment or a claim that the service can currently support 1,000 concurrent users.

## Changes implemented

### Mobile launch and query traffic

- Local session and cached state hydrate without waiting for `/auth/me` or token refresh. Validation continues in the background; transient network errors preserve the restored session, while unauthorized refresh responses clear it.
- Hydration is single-flight, and malformed persisted JSON no longer prevents startup.
- Canteen status polling is 60 seconds, menu polling 120 seconds, and category polling 300 seconds. Order polling runs every 15 seconds only while the app is online and a tracked active order exists.
- Default query freshness was increased and focus-triggered refetches were disabled to avoid redundant foreground traffic.

### Serverless startup and production configuration

- Serverless startup performs read-only Alembic-head and compatibility checks. A stale database fails startup rather than being silently changed by a cold start.
- Serverless startup skips schema synchronization and startup event recovery. Scheduled maintenance remains responsible for recovery in that deployment model.
- Non-serverless startup retains its existing schema synchronization and recovery behavior.
- Production startup requires strong non-default signing secrets, a 32+ character cron secret, a live Razorpay key ID, Razorpay key and webhook secrets, and `RAZORPAY_TEST_MODE=false`.
- The current Alembic head is `6e7f8a9b0c1d`. Apply migrations before deploying the matching application code.

## Verification completed

| Area | Result | Scope |
|---|---|---|
| Backend targeted tests | **10 passed** | SQLite test database; includes schema/startup and production-configuration regressions. PostgreSQL integration behavior is not covered by this run. |
| Mobile typecheck | **Passed** | `npm run typecheck`. |
| Mobile polling tests | **2 passed** | Covers active order, offline state, and malformed/non-active order data. |
| Expo Android export | **Passed** | 1,602 modules; 5.34 MB Hermes bundle. This is a bundle export, not physical-device validation. |
| Web frontend | **Passed** | Typecheck passed, 21 tests passed, production build succeeded in 15.41 seconds (2,197 modules; entry bundle 52.94 kB gzip), and `npm audit` reported 0 vulnerabilities. No web frontend source was changed in this update. |
| Mobile dependency audit | **Unresolved** | `npm audit` reported 49 vulnerabilities: 41 moderate, 7 high, and 1 critical. Remediation requires a planned Expo SDK upgrade; no forced upgrade was applied. |
| Migration head | **Verified** | `alembic heads` reports the single current head `6e7f8a9b0c1d`, which revises `5d6e7f8a9b0c`. |

## Open risks and release blockers

- **1,000-VU capacity is not demonstrated.** The checked-in `performance-testing/raw-results/staging_load_vu_1000.json` reports 24,459 requests, all 24,459 counted as 5xx, zero successful checks, and 698 timeouts. Do not use the reported VU count as a successful capacity result.
- **The historical 400-VU result is not current evidence.** Its local run has not been independently reproduced on this code or against the production-like PostgreSQL/Redis topology.
- **Production and staging load tests remain outstanding.** The full PostgreSQL backend suite and production-like concurrency tests were not run in this environment.
- **Mobile dependency audit remains unresolved.** The current audit reports 49 vulnerabilities (41 moderate, 7 high, 1 critical). Dry-run remediation indicates breaking Expo/React Native upgrades; no forced upgrade was applied. Resolve through a deliberate Expo SDK upgrade and validate native Android/iOS builds.
- **Hosting access is externally blocked.** Vercel reported the account is blocked, and GitHub Actions cannot start because the repository account is locked for billing. No code change can unblock those accounts; deployment and CI evidence require account-owner/support action.
- **No physical-device test was performed.** Verify startup, offline/online transitions, backgrounding, and authenticated order refresh on representative Android and iOS devices before release.

## Recommended release gates

1. Restore Vercel and GitHub Actions access; run CI on the intended commit.
2. Apply Alembic head `6e7f8a9b0c1d` to a backed-up staging database, then run the backend suite against PostgreSQL.
3. Execute staged, production-like k6 runs against PostgreSQL and Redis at increasing concurrency. Require successful functional checks and agreed latency/error thresholds before making any capacity claim.
4. Perform the mobile dependency upgrade as an Expo SDK migration, rerun audit/builds, and validate on physical devices.
5. Promote only after health/readiness endpoints, payment configuration, scheduled maintenance, backups, and monitoring are verified in staging.
