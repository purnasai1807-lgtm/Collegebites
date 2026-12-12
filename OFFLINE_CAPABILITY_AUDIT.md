# Offline Capability Audit

## Web

Implemented: PWA shell, asset caching, read-only menu snapshots, local mutation queue and order-intent persistence.

## Android

Implemented: SecureStore authentication, cached canteens/menu/orders, persistent pending order intents and 30-second reconnection synchronization.

## Critical boundary

No offline cart operation or order intent is a payment-confirmed order. The server remains responsible for availability, exact pricing and Razorpay verification.
