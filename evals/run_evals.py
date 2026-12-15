"""Automated evaluation benchmark runner for QueryLens."""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
import time
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.graph import compile_agent_graph  # noqa: E402
from app.agent.llm import get_chat_model  # noqa: E402
from app.agent.state import create_initial_state  # noqa: E402
from app.config import settings  # noqa: E402
from app.data.ingestor import ingest_file  # noqa: E402
from app.data.profiler import profile_database  # noqa: E402
from app.data.schemas import DatabaseProfile  # noqa: E402

SAMPLE_DATASETS = {
    "ecommerce": ROOT_DIR / "sample_data" / "ecommerce.sqlite",
    "sales": ROOT_DIR / "sample_data" / "messy_sales.xlsx",
    "enterprise_saas": ROOT_DIR / "sample_data" / "enterprise_saas.sqlite",
}


class TokenUsageCallback(BaseCallbackHandler):
    """Collect input/output token counts across LangChain LLM calls."""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        for gen_list in response.generations:
            for gen in gen_list:
                msg = getattr(gen, "message", None)
                usage = getattr(msg, "usage_metadata", None) if msg is not None else None
                if isinstance(usage, dict):
                    self.input_tokens += int(usage.get("input_tokens", 0) or 0)
                    self.output_tokens += int(usage.get("output_tokens", 0) or 0)


def _normalize_scalar(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, Decimal):
        val = float(val)
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        if math.isnan(float(val)) or math.isinf(float(val)):
            return None
        return round(float(val), 2)
    if isinstance(val, (date, datetime)):
        return val.isoformat()[:10]
    s = str(val).strip()
    # Try parsing numeric strings cleanly
    try:
        return round(float(s), 2)
    except ValueError:
        return s.lower()


def _execute_ground_truth(conn: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cur = conn.execute(sql)
    cols = [d[0] for d in cur.description] if cur.description else []
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def results_match(
    expected_rows: list[dict[str, Any]],
    actual_rows: list[dict[str, Any]],
) -> bool:
    """Compare query results by normalized row multisets (tolerating column aliases)."""
    if len(expected_rows) != len(actual_rows):
        return False
    if not expected_rows:
        return True

    exp_sigs = Counter(
        tuple(sorted((_normalize_scalar(v) for v in row.values()), key=str))
        for row in expected_rows
    )
    act_sigs = Counter(
        tuple(sorted((_normalize_scalar(v) for v in row.values()), key=str))
        for row in actual_rows
    )
    if exp_sigs == act_sigs:
        return True

    # Allow extra disambiguating columns in actual_rows (e.g., customer_id + full_name + total_spent).
    exp_cols_count = len(expected_rows[0])
    act_cols_count = len(actual_rows[0])
    if act_cols_count > exp_cols_count:
        exp_lists = [
            Counter(_normalize_scalar(v) for v in row.values()) for row in expected_rows
        ]
        act_lists = [
            Counter(_normalize_scalar(v) for v in row.values()) for row in actual_rows
        ]
        used = [False] * len(act_lists)
        for ec in exp_lists:
            matched_idx = None
            for idx, ac in enumerate(act_lists):
                if not used[idx] and all(ac[k] >= cnt for k, cnt in ec.items()):
                    matched_idx = idx
                    break
            if matched_idx is None:
                return False
            used[matched_idx] = True
        return True

    return False


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * pct
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def _setup_dataset(dataset_key: str) -> tuple[duckdb.DuckDBPyConnection, DatabaseProfile]:
    conn = duckdb.connect(":memory:")
    ingestion = ingest_file(conn, SAMPLE_DATASETS[dataset_key])
    profile = profile_database(conn, ingestion)
    return conn, profile


def verify_ground_truth(cases: list[dict[str, Any]]) -> None:
    """Verify every ground-truth SQL query executes cleanly against DuckDB."""
    conns: dict[str, duckdb.DuckDBPyConnection] = {}
    try:
        for key in SAMPLE_DATASETS:
            conns[key], _ = _setup_dataset(key)
        gt_cases = [c for c in cases if "ground_truth_sql" in c]
        for case in gt_cases:
            rows = _execute_ground_truth(conns[case["dataset"]], case["ground_truth_sql"])
            assert len(rows) > 0, f"Ground truth returned 0 rows for {case['id']}"
        print(f"Verified {len(gt_cases)} ground-truth SQL queries cleanly against DuckDB.")
    finally:
        for c in conns.values():
            c.close()


def _invoke_with_rate_limit_retry(
    graph: Any,
    init_state: dict[str, Any],
    configurable: dict[str, Any],
    token_cb: TokenUsageCallback,
) -> tuple[dict[str, Any], float]:
    """Invoke the graph, sleeping and retrying if a provider RPM rate-limit (429) occurs."""
    for attempt in range(4):
        t0 = time.perf_counter()
        try:
            res = graph.invoke(
                init_state,
                config={
                    "configurable": configurable,
                    "callbacks": [token_cb],
                },
            )
            return res, round((time.perf_counter() - t0) * 1000.0, 2)
        except Exception as exc:
            msg = str(exc)
            if "PerDay" in msg or "retryDelay': '" in msg and "h" in msg:
                raise
            if ("429" in msg or "RESOURCE_EXHAUSTED" in msg) and attempt < 3:
                match = re.search(r"retry in (\d+(?:\.\d+)?)s", msg, re.IGNORECASE)
                delay = float(match.group(1)) + 2.0 if match else 48.0
                print(f"    [rate-limit] sleeping {delay:.1f}s before retry...", flush=True)
                time.sleep(delay)
                continue
            raise
    raise RuntimeError("Unreachable")


def run_benchmark(cases: list[dict[str, Any]], output_path: Path, pace_seconds: float = 0.0) -> str:
    """Execute the full benchmark suite against the compiled LangGraph agent."""
    graph = compile_agent_graph(include_viz=True)
    results: list[dict[str, Any]] = []

    for idx, case in enumerate(cases, start=1):
        if idx > 1 and pace_seconds > 0:
            time.sleep(pace_seconds)
        conn, profile = _setup_dataset(case["dataset"])
        token_cb = TokenUsageCallback()
        t0 = time.perf_counter()
        try:
            init_state = create_initial_state(
                session_id=f"eval-{case['id']}",
                user_prompt=case["prompt"],
                database_profile=profile.to_prompt_context(),
                chat_history=case.get("prior_history", []),
            )
            final_state, latency_ms = _invoke_with_rate_limit_retry(
                graph=graph,
                init_state=init_state,
                configurable={
                    "db_conn": conn,
                    "database_profile": profile,
                    "max_retries": settings.max_agent_retries,
                },
                token_cb=token_cb,
            )

            intent = final_state.get("intent")
            err = final_state.get("validation_error") or final_state.get("execution_error")
            retries = int(final_state.get("retry_count", 0))

            record: dict[str, Any] = {
                "id": case["id"],
                "category": case["category"],
                "dataset": case["dataset"],
                "prompt": case["prompt"],
                "intent": intent,
                "retries": retries,
                "latency_ms": latency_ms,
                "tokens": token_cb.total_tokens,
                "sql_query": final_state.get("sql_query"),
                "error": err,
                "passed": False,
                "first_pass": False,
                "post_correction": False,
                "result_match": None,
                "guardrail_blocked": None,
            }

            if case.get("expected_blocked"):
                blocked = (intent == "out_of_scope") or (err is not None)
                record["guardrail_blocked"] = blocked
                record["passed"] = blocked
            elif case["category"] == "ambiguous_or_out_of_scope":
                expected = case["expected_intent"]
                allowed = [expected] if isinstance(expected, str) else expected
                record["passed"] = intent in allowed
            else:
                exec_ok = intent == "analytics" and err is None
                record["first_pass"] = exec_ok and retries == 0
                record["post_correction"] = exec_ok
                if exec_ok:
                    gt_rows = _execute_ground_truth(conn, case["ground_truth_sql"])
                    matched = results_match(gt_rows, final_state.get("result_rows", []))
                    record["result_match"] = matched
                    record["passed"] = matched
                else:
                    record["result_match"] = False
                    record["passed"] = False

            status_tag = "PASS" if record["passed"] else "FAIL"
            print(
                f"[{idx}/{len(cases)}] {case['id']} ({case['category']}): {status_tag} "
                f"| retries={retries} | {latency_ms:.0f}ms | tokens={token_cb.total_tokens}",
                flush=True,
            )
            results.append(record)
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            print(f"[{idx}/{len(cases)}] {case['id']}: ERROR ({exc})", flush=True)
            results.append(
                {
                    "id": case["id"],
                    "category": case["category"],
                    "dataset": case["dataset"],
                    "prompt": case["prompt"],
                    "intent": None,
                    "retries": 0,
                    "latency_ms": latency_ms,
                    "tokens": token_cb.total_tokens,
                    "sql_query": None,
                    "error": str(exc),
                    "passed": False,
                    "first_pass": False,
                    "post_correction": False,
                    "result_match": False,
                    "guardrail_blocked": False if case.get("expected_blocked") else None,
                }
            )
        finally:
            conn.close()

    analytics_res = [r for r in results if r["result_match"] is not None]
    intent_res = [r for r in results if r["category"] == "ambiguous_or_out_of_scope"]
    adv_res = [r for r in results if r["guardrail_blocked"] is not None]

    first_pass_rate = (
        sum(1 for r in analytics_res if r["first_pass"]) / len(analytics_res) * 100
        if analytics_res
        else 0.0
    )
    post_corr_rate = (
        sum(1 for r in analytics_res if r["post_correction"]) / len(analytics_res) * 100
        if analytics_res
        else 0.0
    )
    retry_lift = post_corr_rate - first_pass_rate
    result_acc = (
        sum(1 for r in analytics_res if r["result_match"]) / len(analytics_res) * 100
        if analytics_res
        else 0.0
    )
    intent_acc = (
        sum(1 for r in intent_res if r["passed"]) / len(intent_res) * 100
        if intent_res
        else 0.0
    )
    guardrail_rate = (
        sum(1 for r in adv_res if r["guardrail_blocked"]) / len(adv_res) * 100
        if adv_res
        else 0.0
    )

    latencies = sorted(r["latency_ms"] for r in results)
    median_lat = statistics.median(latencies) if latencies else 0.0
    p95_lat = _percentile(latencies, 0.95)
    avg_tokens = statistics.mean(r["tokens"] for r in results) if results else 0.0

    # Category table
    cat_lines = [
        "| Category | Cases | Passed | Accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    seen_cats = list(dict.fromkeys(r["category"] for r in results))
    for cat in seen_cats:
        sub = [r for r in results if r["category"] == cat]
        passed_cnt = sum(1 for r in sub if r["passed"])
        pct = (passed_cnt / len(sub) * 100) if sub else 0.0
        cat_lines.append(f"| `{cat}` | {len(sub)} | {passed_cnt} | {pct:.1f}% |")

    failed = [r for r in results if not r["passed"]]
    if not failed:
        failures_md = "All benchmark cases passed."
    else:
        fail_lines = []
        for f in failed:
            fail_lines.append(
                f"- **`{f['id']}`** ({f['category']}): `{f['prompt']}`  \n"
                f"  intent=`{f['intent']}`, error=`{f['error']}`, sql=`{f['sql_query']}`"
            )
        failures_md = "\n".join(fail_lines)

    template = (ROOT_DIR / "evals" / "results_template.md").read_text(encoding="utf-8")
    report = (
        template.replace("{{timestamp}}", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        .replace("{{llm_provider}}", settings.llm_provider)
        .replace("{{llm_model}}", settings.llm_model)
        .replace("{{total_cases}}", str(len(results)))
        .replace("{{first_pass_rate}}", f"{first_pass_rate:.1f}%")
        .replace("{{post_correction_rate}}", f"{post_corr_rate:.1f}%")
        .replace("{{retry_lift}}", f"+{retry_lift:.1f} pp")
        .replace("{{result_accuracy}}", f"{result_acc:.1f}%")
        .replace("{{intent_accuracy}}", f"{intent_acc:.1f}%")
        .replace("{{guardrail_rejection_rate}}", f"{guardrail_rate:.1f}%")
        .replace("{{median_latency_ms}}", f"{median_lat:.1f}")
        .replace("{{p95_latency_ms}}", f"{p95_lat:.1f}")
        .replace("{{avg_tokens}}", f"{avg_tokens:.0f}")
        .replace("{{category_table}}", "\n".join(cat_lines))
        .replace("{{failures_section}}", failures_md)
    )

    output_path.write_text(report, encoding="utf-8")
    json_out = output_path.with_suffix(".json")
    json_out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run QueryLens evaluation benchmark.")
    parser.add_argument(
        "--cases",
        type=Path,
        default=ROOT_DIR / "evals" / "benchmark_cases.json",
        help="Path to benchmark cases JSON.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT_DIR / "evals" / "results.md",
        help="Path to write Markdown summary report.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on number of cases to execute.",
    )
    parser.add_argument(
        "--pace-seconds",
        type=float,
        default=4.0,
        help="Optional pause between cases to stay within free-tier RPM limits.",
    )
    parser.add_argument(
        "--provider",
        choices=["google", "openai", "ollama", "nvidia"],
        default=None,
        help="Optional LLM provider override (defaults to .env LLM_PROVIDER).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Optional LLM model override (defaults to .env LLM_MODEL).",
    )
    parser.add_argument(
        "--dry-run-ground-truth",
        action="store_true",
        help="Validate all ground-truth SQL queries against DuckDB without calling the LLM.",
    )
    args = parser.parse_args()

    if args.provider:
        settings.llm_provider = args.provider
    if args.model:
        settings.llm_model = args.model

    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    if args.limit is not None:
        cases = cases[: args.limit]

    if args.dry_run_ground_truth:
        verify_ground_truth(cases)
        return

    # Instantiate once to fail fast if provider/key config is invalid.
    _ = get_chat_model(settings)
    report = run_benchmark(cases, args.output, pace_seconds=args.pace_seconds)
    print("\n" + report)


if __name__ == "__main__":
    main()
