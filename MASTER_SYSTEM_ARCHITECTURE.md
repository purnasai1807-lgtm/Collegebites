# CollegeBites Master System Architecture

CollegeBites is an existing React/Vite PWA, Expo Android application and FastAPI/Neon PostgreSQL platform. React and Android share the same `/api/v1` order, payment, receipt and realtime contracts.

## Primary request flow

1. Edge/CDN serves the PWA.
2. FastAPI validates authentication and authorization.
3. PostgreSQL is authoritative for users, carts, orders, payments, QR state and receipts.
4. Redis provides caching and coordination only.
5. SSE/WebSocket pushes kitchen, pickup and notification events.
6. Verified payment creates immutable receipt snapshots and two idempotent print jobs.
7. Local print agents claim jobs and report checkpoints/completion/failure.

## Trust boundaries

- Browser and mobile order totals are not authoritative.
- Backend recalculates item prices.
- Razorpay success is never accepted without server verification.
- Locally stored order intents are not confirmed orders.
- Print agents are authenticated devices but never authorize payments or orders.
