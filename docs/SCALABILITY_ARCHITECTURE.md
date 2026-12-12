# CollegeBites Scalability Architecture

The PWA and Expo app share a FastAPI/Neon/Redis backend. FastAPI uses bounded pools and Redis cache-aside. PostgreSQL remains authoritative for orders, payments, QR state and print jobs.

Realtime updates use SSE/WebSocket with reconnect and polling fallback. Print jobs use durable database state and authenticated local agents.

Verified capacity is bounded by Neon connections, Redis throughput, server instances, CDN capacity and provider limits. 2,000-user support requires an isolated mixed-workload run and infrastructure evidence.
