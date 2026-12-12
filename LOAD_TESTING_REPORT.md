# CollegeBites Load Testing Report

## Status

No current 100/250/500/1,000/1,500/2,000/3,000-VU result can be verified by this repository state alone. The environment available for this update could not complete all automated suites because:

- Python 3.13 could not load the local psycopg binary due to an application-control/DLL block.
- The Node/npm shell environment had an invalid `COMSPEC` path, and has now been corrected only for individual commands.
- A PostgreSQL staging URL or running isolated backend was not available during validation.

## Required matrix

Run the capacity script against a dedicated isolated staging deployment:

| Stage | Concurrent VUs |
|---|---:|
| Initial | 100 |
| Intermediate | 250 |
| Medium | 500 |
| High | 1,000 |
| Extreme | 1,500 |
| Target | 2,000 |
| Stress | 3,000 |

## Script

Use [performance-testing/k6-test-scripts/08_capacity_matrix_readonly.js](performance-testing/k6-test-scripts/08_capacity_matrix_readonly.js).

The script is read-only: it exercises public canteen, public-board and health endpoints only. It must not be used against production.

## Acceptance targets

- Initial page load: under 2 seconds
- Cached API P95: under 200 ms
- Normal API P95: under 500 ms
- Database query P95: under 200 ms
- API error rate: under 1%
- Duplicate orders: zero
- Incorrect payment states: zero
- Unhandled application crashes: zero

## Results

Actual results remain to be filled only from an executed isolated staging run. No fabricated capacity or latency values are recorded.
