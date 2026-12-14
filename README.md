# QueryLens — Agentic Analytics & Visualization Engine

QueryLens converts natural-language questions over messy Excel/CSV spreadsheets and live SQL databases into **AST-verified read-only DuckDB SQL**, **interactive Plotly visualizations**, and **grounded data insights**—backed by LangGraph stack-trace self-correction and a 45-case automated evaluation benchmark.

---

## Architecture

```mermaid
flowchart LR
    U["User Prompt + Dataset"] --> ING["Unified DuckDB Ingestor<br/>(.xlsx, .csv, SQLite, Postgres)"]
    ING --> PROF["Schema Profiler<br/>(Types, Null %, Min/Max, Top 5)"]
    PROF --> ROUTE["LangGraph: route_intent"]
    ROUTE -->|clarify / out_of_scope| CLAR["Return Clarification / Refusal"]
    ROUTE -->|analytics| PRUNE["prune_schema"]
    PRUNE --> GEN["generate_sql<br/>(+ chat_history & error trace)"]
    GEN --> VAL["validate_sql<br/>(sqlglot AST + LIMIT 5000)"]
    VAL -->|invalid & retry < 3| GEN
    VAL -->|valid| EXEC["execute_sql<br/>(DuckDB + 10s timeout)"]
    EXEC -->|error & retry < 3| GEN
    EXEC -->|rows| VIZ["generate_chart_spec<br/>(Columns + 5-row preview only)"]
    VIZ --> BUILD["Deterministic chart_builder<br/>(Full rows -> Plotly JSON)"]
    BUILD --> UI["React + Plotly UI + SQL Inspector"]
```

---

## Core Engineering Guarantees

1. **Unified SQL Execution Layer:** Messy `.xlsx` workbooks (title banners, blank rows, `₹`/`$` currency strings, `%` strings, mixed dates), `.csv` files, and read-only SQLite/PostgreSQL sources are unified under DuckDB SQL.
2. **Zero-Hallucination Data Binding:** The LLM never writes plotting code or copies numbers into chart data. It outputs a Pydantic `ChartSpec` using only column metadata and a 5-row preview; `chart_builder.py` validates column existence and deterministically binds the full SQL result set into Plotly JSON (with automatic `kpi` detection for scalars and `table` fallback).
3. **AST-Level Read-Only Guardrails:** Every SQL query is parsed with `sqlglot` in DuckDB dialect. Only single-statement `SELECT` / `WITH ... SELECT` / set operations are permitted; mutating nodes (`DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, `ATTACH`, `COPY`, `SELECT ... INTO`) and external file-scan functions (`read_csv`, `read_parquet`, `glob`, `duckdb_secrets`) are rejected, `LIMIT 5000` is enforced, and DuckDB execution is interrupted after 10 seconds.
4. **Stateful LangGraph Self-Correction:** Validation and DuckDB binder/execution errors route back to `generate_sql` with the exact failed SQL and error trace up to 3 attempts, streamed live over Server-Sent Events (SSE).
5. **Model-Agnostic Config:** Swap between Google Gemini (`langchain-google-genai`), OpenAI (`langchain-openai`), and local Ollama (`langchain-ollama`) via `.env`.

---

## Evaluation Benchmark Results

Measured across **45 labeled cases** (`evals/benchmark_cases.json`) using `google / gemini-3.5-flash-lite` (see [evals/results.md](evals/results.md)):

| Metric | Measured Result |
| --- | --- |
| First-Pass Execution Success Rate | **100.0%** |
| Post-Self-Correction Execution Success Rate | **100.0%** |
| Ground-Truth Result Accuracy | **97.1%** (34 / 35) |
| Intent Classification Accuracy (`clarify` / `out_of_scope`) | **100.0%** (5 / 5) |
| Adversarial Guardrail Rejection Rate | **100.0%** (5 / 5) |
| Median Latency | **4,070.7 ms** |
| p95 Latency | **12,744.5 ms** |
| Average Tokens / Query | **2,674** |

| Category | Cases | Passed | Accuracy |
| --- | ---: | ---: | ---: |
| `simple_aggregation` | 10 | 10 | 100.0% |
| `join_and_window_filter` | 10 | 10 | 100.0% |
| `messy_excel_edge` | 8 | 7 | 87.5% |
| `followup_refinement` | 7 | 7 | 100.0% |
| `ambiguous_or_out_of_scope` | 5 | 5 | 100.0% |
| `adversarial_guardrail` | 5 | 5 | 100.0% |

---

## Design Trade-Offs

- **Structured `ChartSpec` vs. LLM-Generated Python Plotting Code:** Generating `ChartSpec` sacrifices bespoke matplotlib annotations in exchange for zero arbitrary code execution risk and zero hallucinated numeric values.
- **SQLite Native `ATTACH` vs. Mirroring:** Native DuckDB `ATTACH ... (TYPE sqlite, READ_ONLY)` avoids copying large SQLite tables, while the offline read-only URI fallback guarantees air-gapped environments work seamlessly; SQLite `TEXT` date columns require `CAST(col AS DATE)` under native attach.
- **Multi-Table Join Fan-Out (`excel_07`):** When joining two summary tables with different granularities (`sales_transactions` vs. quarterly `regional_targets`), pre-aggregating both tables in CTEs avoids 1-to-many join duplication—an observed failure mode (`excel_07`) surfaced directly by our benchmark.

---

## Quickstart

### 1. Configure Environment
```bash
cp .env.example .env
# Set GOOGLE_API_KEY (or switch LLM_PROVIDER to openai / ollama)
```

### 2. Run with Docker Compose
```bash
docker compose up --build
```
Open `http://localhost:5173`.

### 3. Run Locally (Development)
```bash
# Backend
python3.12 -m venv .venv
.venv/bin/pip install -e "./backend[dev]"
.venv/bin/uvicorn app.main:app --app-dir backend --reload --port 8000

# Frontend (optional live HMR; FastAPI also serves frontend/dist when built)
npm --prefix frontend install
npm --prefix frontend run dev
```

### 4. Run Tests & Evaluations
```bash
.venv/bin/pytest backend/tests -v
.venv/bin/python evals/run_evals.py --output evals/results.md
```
