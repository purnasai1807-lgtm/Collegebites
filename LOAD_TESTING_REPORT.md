# CollegeBites Load Testing Report

Required matrix: 100, 250, 500, 1,000, 1,500, 2,000 and 3,000 VUs.

The 100–3,000 read-only k6 script is [08_capacity_matrix_readonly.js](performance-testing/k6-test-scripts/08_capacity_matrix_readonly.js).

Actual capacity remains unverified because no isolated PostgreSQL/Redis staging deployment and physical infrastructure telemetry were available. No successful capacity or latency values are fabricated.
