# Security and Reliability Report

## Authentication

JWT/refresh sessions, role checks, guest access tokens and signed QR values remain backend-controlled.

## Payment

Razorpay webhook/signature and amount verification remain authoritative. Offline records do not alter payment state.

## Printing

Print-agent credentials are secret, jobs require confirmed orders, and uncertain outcomes require staff verification rather than blind resend.

## Resilience

Redis is optional cache/rate-limit infrastructure. Database state remains authoritative. Request, DB and retry boundaries preserve current order correctness.
