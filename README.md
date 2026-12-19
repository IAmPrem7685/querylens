# QueryLens — Dual-Workspace Agentic Analytics & Dashboard Studio

**Live Demo:** [https://3-111-113-33.sslip.io/](https://3-111-113-33.sslip.io/)

QueryLens is an Applied AI analytics platform that turns messy spreadsheets (`.xlsx`/`.csv`) and relational SQL databases (SQLite/PostgreSQL) into **AST-verified DuckDB SQL**, **interactive Plotly visualizations**, and **parallel multi-widget dashboards**—with Zero-LLM global & click-to-cross-filtering, surgical conversational edits, and deterministic spike root-cause attribution.

---

## Dual-Workspace Architecture

QueryLens connects two complementary workspaces via a shared `session_id` (isolated DuckDB engine + `DatabaseProfile`):

1. **Deep-Dive Explorer (V1):** Conversational SQL & chart generation with live SSE step tracing, stack-trace self-correction (up to 3 retries), SQL/Data Inspector, CSV/PNG export, and **Pin to Dashboard**.
2. **Dashboard Studio (V2):** One-click **Auto-Generate Dashboard** (persona-aware: `Executive`, `Product`, `Operations`) via LangGraph `Send` parallel fan-out, **Zero-LLM** global & click-to-cross-filtering via `sqlglot` AST subquery rewriting, surgical conversational edits, **Explain This Spike** variance attribution, and **Deep-Dive in Explorer**.

```mermaid
flowchart LR
    U["Dataset (.xlsx, .csv, SQLite, Postgres)"] --> ING["Unified DuckDB Ingestor + Profiler"]
    ING --> EXP["Deep-Dive Explorer (V1)<br/>LangGraph Self-Correction Loop"]
    ING --> DASH["Dashboard Studio (V2)<br/>plan_dashboard -> Send Workers"]
    EXP -->|Pin to Dashboard| DASH
    DASH -->|Deep-Dive in Explorer| EXP
    DASH --> FLT["Zero-LLM Filter Engine<br/>(sqlglot AST Subquery Rewrite)"]
    DASH --> DRV["Explain This Spike<br/>(DuckDB Drivers -> Grounded Narration)"]
    FLT --> DUCK["DuckDB + AST Guardrails + EXPLAIN"]
    EXP --> DUCK
    DRV --> DUCK
    DUCK --> BUILD["Deterministic ChartBuilder<br/>(Full Rows -> Plotly JSON)"]
```

---

## Core Engineering Guarantees

1. **Unified DuckDB SQL Layer:** Messy Excel sheets (merged title banners, blank rows, `₹`/`$` currency strings, `%` strings, mixed dates), CSVs, and read-only SQLite/PostgreSQL sources share one SQL execution layer.
2. **Zero-Hallucination Data Binding:** LLMs never write plotting code or copy numbers. They emit a Pydantic `ChartSpec` from column metadata and a 5-row preview; `chart_builder.py` validates column existence and deterministically binds full DuckDB results into Plotly JSON.
3. **AST-Level Read-Only Guardrails + `EXPLAIN` Dry-Run:** Every SQL statement is parsed via `sqlglot` (`duckdb` dialect). Only single-statement read-only `SELECT` / `WITH ... SELECT` / set queries are allowed; mutating operations and external file-scan functions (`read_csv`, `read_parquet`, `glob`, `duckdb_secrets`) are blocked, `LIMIT 5000` is enforced, and DuckDB executes a fast `EXPLAIN` binder check + 10-second interrupt timeout.
4. **Zero-LLM AST Subquery Filtering:** Global filters and click-to-cross-filters walk the `sqlglot` AST, substitute matching `exp.Table` nodes (excluding CTE aliases) with `(SELECT * FROM "table" WHERE ...) AS "alias"` built strictly from schema-verified columns and typed literals, revalidate via `validate_and_sanitize_sql`, and refresh only affected widgets (`llm_tokens: 0`).
5. **Grounded Spike Attribution:** `driver_analysis.py` computes baseline vs. selected-point deltas across all categorical dimensions deterministically in DuckDB first, passing only the top 3 verified drivers to the LLM for narration.
6. **Demo Quota Protection & BYOK:** Configurable in-memory sliding-window per-IP rate limiting (`15` LLM requests/hour default) plus optional `X-LLM-API-Key` Bring-Your-Own-Key header (stored in browser `sessionStorage` only; never logged or persisted on the server).

---

## Evaluation Benchmarks

### V1 Explorer Benchmark (45 Labeled Cases)

Measured via [evals/run_evals.py](evals/run_evals.py) (`google / gemini-3.5-flash-lite`, full report in [evals/results.md](evals/results.md)):

| Metric | Measured Result |
| --- | --- |
| First-Pass Execution Success Rate | **100.0%** |
| Post-Self-Correction Execution Success Rate | **100.0%** |
| Ground-Truth Result Accuracy | **97.1%** (34 / 35) |
| Intent Classification Accuracy (`clarify` / `out_of_scope`) | **100.0%** (5 / 5) |
| Adversarial Guardrail Rejection Rate | **100.0%** (5 / 5) |
| Median Latency / p95 Latency | **4,070.7 ms** / **12,744.5 ms** |
| Average Tokens / Query | **2,674** |

### Complex 6-Table Enterprise SaaS Benchmark (24 Labeled Cases)

Stress-tested on `sample_data/enterprise_saas.sqlite` (6 relational tables, self-referencing `sales_reps.manager_id`, nullable dates/scores, anti-joins, join fan-out traps, and window functions) via [evals/run_evals.py](evals/run_evals.py) (`google / gemini-3.1-flash-lite`, full report in [evals/complex_results.md](evals/complex_results.md)):

| Metric | Measured Result |
| --- | --- |
| First-Pass Execution Success Rate | **100.0%** |
| Ground-Truth Result Accuracy | **94.7%** (18 / 19; `cx_window_01` used `DATE_TRUNC` date format vs `STRFTIME`) |
| Multi-Hop & Self-Joins (`multi_hop_join`) | **100.0%** (4 / 4) |
| Join Fan-Out Avoidance (`fanout_avoidance`) | **100.0%** (2 / 2) |
| Nullable Dates & Anti-Joins (`nullable_and_antijoin`) | **100.0%** (5 / 5) |
| Complex Multi-Turn Follow-Ups (`complex_followup`) | **100.0%** (3 / 3) |
| Intent & Adversarial Guardrails | **100.0%** (5 / 5) |
| Median Latency / p95 Latency | **8,115.6 ms** / **18,133.0 ms** |

### V2 Dashboard Studio Benchmark

Measured via [evals/run_v2_evals.py](evals/run_v2_evals.py) (`google / gemini-3.5-flash-lite`, full report in [evals/v2_results.md](evals/v2_results.md)):

| Area | Metric | Measured Result |
| --- | --- | --- |
| **Zero-LLM Filtering** | LLM Tokens Consumed on Filter Refresh | **0** |
| **Zero-LLM Filtering** | Filter Result Accuracy (10 cases) | **100.0%** |
| **Zero-LLM Filtering** | Median / p95 Refresh Latency | **6.65 ms** / **23.50 ms** |
| **Zero-LLM Filtering** | Adversarial Filter Injection Block Rate (6 cases) | **100.0%** |
| **Surgical Edits** | Edit Classification Accuracy (4 cases) | **100.0%** |
| **Surgical Edits** | Untouched Widget Preservation Rate | **100.0%** |
| **6-Widget Generation** | Parallel (`Send`) vs. Sequential Wall-Clock | **26,477.6 ms** vs. **12,392.1 ms** (`0.47x`, 6/6 succeeded) |

---

## Key Engineering Trade-Offs

- **AST Subquery Substitution vs. Outer `WHERE` Append:** Wrapping matching `exp.Table` nodes in `(SELECT * FROM tbl WHERE ...)` preserves outer `GROUP BY`, `HAVING`, window functions, `LEFT JOIN` semantics, and CTE scopes cleanly without brittle regex/string patching.
- **Parallel `Send` Fan-Out Under Free-Tier RPM Quotas:** On a 15-RPM free-tier key, bursting 6 parallel workers + 1 planner call triggers provider-side burst throttling (`26.5s` vs. `12.4s` sequential), while still delivering progressive widget-by-widget SSE streaming to the UI and scaling immediately under higher-RPM/paid tiers.
- **Structured `ChartSpec` vs. LLM-Generated Plotting Code:** Trading free-form matplotlib code for validated `ChartSpec` + deterministic Plotly JSON guarantees zero arbitrary code execution and zero hallucinated chart values.
- **Multi-Table Join Fan-Out (`excel_07`):** Joining transactional and quarterly target tables without pre-aggregating can inflate sums (surfaced by V1 eval case `excel_07`).

---

## Quickstart & Deployment

### 1. Configure Environment
```bash
cp .env.example .env
# Set GOOGLE_API_KEY (or switch LLM_PROVIDER to openai / ollama)
```

### 2. Run Locally (Single Command)
```bash
# Backend + built frontend UI served at http://127.0.0.1:8000/
.venv/bin/uvicorn app.main:app --app-dir backend --reload --port 8000

# Optional frontend HMR dev server at http://localhost:5173/
npm --prefix frontend run dev
```

### 3. Single-Container Production Build (Render / Google Cloud Run)
The root [Dockerfile](Dockerfile) builds `frontend/dist` and serves both `/api/*` and the static React UI on `$PORT`:
```bash
docker build -t querylens-studio .
docker run -p 8000:8000 --env-file .env querylens-studio
```
Or deploy directly on Render using the included [render.yaml](render.yaml) Blueprint (1-click free-tier web service), or run two-container local compose via `docker compose up --build`.

### 4. Run Tests & Evaluations
```bash
# All 55 unit & integration tests (V1 + V2)
.venv/bin/pytest backend/tests -v

# V1 benchmark (supports --provider and --model overrides)
.venv/bin/python evals/run_evals.py --output evals/results.md

# V2 benchmark (Parallel Send, Zero-LLM Filters, Surgical Edits)
.venv/bin/python evals/run_v2_evals.py --output evals/v2_results.md
```
