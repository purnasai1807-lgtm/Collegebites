# System Architecture Audit

## Audited areas

- React/Vite route splitting and TanStack Query.
- Expo React Native application.
- FastAPI route/services/models.
- PostgreSQL, Redis and print persistence.
- Payment and QR lifecycle.
- Kitchen/pickup realtime.
- PWA, mobile caching and offline queues.

## Confirmed implementation

- Existing route-level lazy loading and realtime fallback remain.
- Redis cache-aside and namespace invalidation remain.
- SQLAlchemy PgBouncer/serverless pool handling remains.
- Payment checkout and receipt creation are backend-authoritative.
- Kitchen/customer receipt separation and dual QR payloads remain.
- Persistent print jobs and authenticated print-agent checkpointing remain.

## Remaining work

Physical printer, 2,000–3,000 concurrent infrastructure and local edge runtime require external staging/hardware.
