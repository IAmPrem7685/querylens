# QueryLens V2 Dashboard Studio Benchmark Report

**Run Timestamp:** 2026-12-14 11:27 UTC  
**LLM Provider / Model:** google / `gemini-3.5-flash-lite`

## 1. Parallel (`Send`) vs. Sequential 6-Widget Generation

| Metric | Value |
| --- | --- |
| Parallel (`Send`) Latency (6 widgets) | **26477.6 ms** (6/6 succeeded) |
| Sequential Baseline Latency (6 widgets) | **12392.1 ms** (6/6 succeeded) |
| Parallel Speedup Ratio | **0.47x** |

## 2. Zero-LLM SQLGlot AST Filtering & Injection Safety

| Metric | Value |
| --- | --- |
| LLM Tokens Consumed on Filter Refresh | **0** |
| Filter Result Accuracy (10 cases) | **100.0%** |
| Filter Refresh Median Latency | **6.65 ms** |
| Filter Refresh p95 Latency | **23.50 ms** |
| Adversarial Filter Injection Block Rate (6 cases) | **100.0%** |

## 3. Surgical Dashboard Edits

| Metric | Value |
| --- | --- |
| Edit Classification Accuracy (4 cases) | **100.0%** |
| Untouched Widget Preservation Rate | **100.0%** |
