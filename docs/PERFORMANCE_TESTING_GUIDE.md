# CollegeBites Performance Testing Guide

## Safety

- Never run write/load tests against production.
- Use isolated PostgreSQL, Redis and payment test credentials.
- Use Razorpay test mechanisms and test accounts only.
- Do not create fake paid production orders.

## Existing k6 suites

The existing scripts are in [performance-testing/k6-test-scripts](performance-testing/k6-test-scripts).

## Capacity matrix

Run the readonly mixed-read matrix:

```powershell
.\performance-testing\bin\k6.exe run `
  -e BASE_URL="http://127.0.0.1:8010" `
  -e PEAK_VUS=2000 `
  -e DURATION="2m" `
  .\performance-testing\k6-test-scripts\08_capacity_matrix_readonly.js
```

For individual levels, set `PEAK_VUS` to `100`, `250`, `500`, `1000`, `1500`, `2000` or `3000`.

## Metrics to capture

- RPS and RPM
- P50/P95/P99 latency
- HTTP error and timeout rates
- SQLAlchemy pool checked-in/checked-out/overflow
- Redis P95 and error/circuit state
- CPU and memory
- database query P95
- order/pickup duplicate counts

## Staging setup

Start only in an isolated environment, seed test accounts and run migrations before k6. Confirm cache and database health:

```text
GET /health
GET /health/ready
```

Record k6 JSON/CSV output, infrastructure screenshots or telemetry exports, and infrastructure SKU/limits with every report.
