# Performance Testing Guide

Use the k6 scripts in `performance-testing/k6-test-scripts` against isolated staging only.

Required levels:

- 100
- 250
- 500
- 1,000
- 1,500
- 2,000
- 3,000

The capacity script currently performs read-only public/browse checks. Mixed write, payment, kitchen and print scenarios require isolated test credentials and must not use real transactions.
