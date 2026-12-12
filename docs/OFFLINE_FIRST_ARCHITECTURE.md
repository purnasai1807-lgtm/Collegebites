# Offline-First Architecture

## Web PWA

The PWA precaches the application shell and static assets. Previously loaded menu/canteen snapshots are cached locally, and sensitive checkout/payment routes are never cached or queued as success.

The service worker listens for `collegebites-offline-sync` and asks active application windows to flush persistent mutations.

## Android

Expo stores authentication and safe menu/order snapshots in SecureStore. The checkout screen now stores a pending order intent locally when the server is unreachable.

## Rules

- Cached menu is read-only.
- Cart operations require later server revalidation.
- Order intents require live server submission.
- No offline success, payment, token or QR is simulated.
