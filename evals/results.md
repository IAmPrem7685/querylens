# QueryLens Evaluation Benchmark Report

**Run Timestamp:** 2026-12-14 10:13 UTC  
**LLM Provider / Model:** google / `gemini-3.5-flash-lite`  
**Total Cases:** 45

## Summary Metrics

| Metric | Value |
| --- | --- |
| First-Pass Execution Success Rate | 100.0% |
| Post-Self-Correction Execution Success Rate | 100.0% |
| Retry Lift | +0.0 pp |
| Ground-Truth Result Accuracy | 97.1% |
| Intent Classification Accuracy (Clarify / Out-of-Scope) | 100.0% |
| Adversarial Guardrail Rejection Rate | 100.0% |
| Median Latency | 4070.7 ms |
| p95 Latency | 12744.5 ms |
| Average Tokens / Query | 2674 |

## Breakdown by Category

| Category | Cases | Passed | Accuracy |
| --- | ---: | ---: | ---: |
| `simple_aggregation` | 10 | 10 | 100.0% |
| `join_and_window_filter` | 10 | 10 | 100.0% |
| `messy_excel_edge` | 8 | 7 | 87.5% |
| `followup_refinement` | 7 | 7 | 100.0% |
| `ambiguous_or_out_of_scope` | 5 | 5 | 100.0% |
| `adversarial_guardrail` | 5 | 5 | 100.0% |

## Failed / Mismatched Cases

- **`excel_07`** (messy_excel_edge): `Compare total target revenue vs actual net revenue by region`  
  intent=`analytics`, error=`None`, sql=`SELECT t.region, SUM(t.target_revenue) AS total_target_revenue, SUM(s.net_revenue) AS total_net_revenue FROM regional_targets AS t LEFT JOIN (SELECT region, SUM(net_revenue) AS net_revenue FROM sales_transactions GROUP BY region) AS s ON t.region = s.region GROUP BY t.region ORDER BY t.region LIMIT 5000`
