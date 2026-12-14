# QueryLens Evaluation Benchmark Report

**Run Timestamp:** 2026-12-14 12:03 UTC  
**LLM Provider / Model:** google / `gemini-3.1-flash-lite`  
**Total Cases:** 24

## Summary Metrics

| Metric | Value |
| --- | --- |
| First-Pass Execution Success Rate | 100.0% |
| Post-Self-Correction Execution Success Rate | 100.0% |
| Retry Lift | +0.0 pp |
| Ground-Truth Result Accuracy | 94.7% |
| Intent Classification Accuracy (Clarify / Out-of-Scope) | 100.0% |
| Adversarial Guardrail Rejection Rate | 100.0% |
| Median Latency | 8115.6 ms |
| p95 Latency | 18133.0 ms |
| Average Tokens / Query | 4954 |

## Breakdown by Category

| Category | Cases | Passed | Accuracy |
| --- | ---: | ---: | ---: |
| `multi_hop_join` | 4 | 4 | 100.0% |
| `fanout_avoidance` | 2 | 2 | 100.0% |
| `nullable_and_antijoin` | 5 | 5 | 100.0% |
| `window_and_cte` | 5 | 4 | 80.0% |
| `complex_followup` | 3 | 3 | 100.0% |
| `ambiguous_or_out_of_scope` | 2 | 2 | 100.0% |
| `adversarial_guardrail` | 3 | 3 | 100.0% |

## Failed / Mismatched Cases

- **`cx_window_01`** (window_and_cte): `Show monthly paid invoice revenue by issued_date in 2025 with running cumulative revenue ordered by month`  
  intent=`analytics`, error=`None`, sql=`WITH monthly_revenue AS (SELECT DATE_TRUNC('MONTH', issued_date) AS month, SUM(total_usd) AS monthly_total FROM invoices WHERE payment_status = 'Paid' AND EXTRACT(YEAR FROM issued_date) = 2025 GROUP BY 1) SELECT month, monthly_total, SUM(monthly_total) OVER (ORDER BY month) AS cumulative_revenue FROM monthly_revenue ORDER BY month LIMIT 5000`
