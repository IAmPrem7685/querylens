# QueryLens Evaluation Benchmark Report

**Run Timestamp:** {{timestamp}}  
**LLM Provider / Model:** {{llm_provider}} / `{{llm_model}}`  
**Total Cases:** {{total_cases}}

## Summary Metrics

| Metric | Value |
| --- | --- |
| First-Pass Execution Success Rate | {{first_pass_rate}} |
| Post-Self-Correction Execution Success Rate | {{post_correction_rate}} |
| Retry Lift | {{retry_lift}} |
| Ground-Truth Result Accuracy | {{result_accuracy}} |
| Intent Classification Accuracy (Clarify / Out-of-Scope) | {{intent_accuracy}} |
| Adversarial Guardrail Rejection Rate | {{guardrail_rejection_rate}} |
| Median Latency | {{median_latency_ms}} ms |
| p95 Latency | {{p95_latency_ms}} ms |
| Average Tokens / Query | {{avg_tokens}} |

## Breakdown by Category

{{category_table}}

## Failed / Mismatched Cases

{{failures_section}}
