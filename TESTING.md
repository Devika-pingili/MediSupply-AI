# Testing guide
Run `py -m pytest -q` from `backend/`. Current automated tests cover stockout days/reorder math, critical risk classification, near-expiry and expired classification.

Manual smoke checks:
1. Start API and confirm `/api/health`.
2. Confirm dashboard returns five facilities and 18 medicines.
3. Inspect `/api/batches` and `/api/intelligence`.
4. Query FEFO endpoint and confirm expiry ascending.
5. Create a valid transfer, approve once, attempt approval again (must be rejected).
6. Record an out-of-range simulated temperature on the insulin batch and verify HOLD + alert.
7. Run `/api/simulate` and confirm batch quantities are unchanged.
8. Download each PDF report.
