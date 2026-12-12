# Offline Synchronization Design

## Web

The web sync store persists safe staff mutations with idempotency keys. Checkout order intents are stored separately and submitted only after connectivity recovery.

## Android

Pending order intents remain in SecureStore with idempotency keys. The app retries every 30 seconds while online and preserves pending/conflict states.

## Server authority

On reconnect, the server receives the normal checkout payload, recalculates prices and validates availability. Razorpay payment remains required for online checkout.
