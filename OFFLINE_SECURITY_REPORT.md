# Offline Security Report

- Payment, signature and credential fields are excluded from web offline snapshots.
- Guest access tokens are not offline-authorized credentials.
- Order intents cannot issue tokens or QR codes.
- Android SecureStore holds safe app state and authenticating secrets.
- Reconnected submissions use server checkout and normal authentication/idempotency.
- Server payment verification remains authoritative.
