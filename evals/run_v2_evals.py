"""Automated V2 Dashboard Studio benchmark runner: parallel Send speedup, Zero-LLM filters, and surgical edits."""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(ROOT_DIR / "evals") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "evals"))

from app.agent.dashboard_graph import (  # noqa: E402
    PlannedWidgetSpec,
    apply_dashboard_patch,
    build_single_widget,
    classify_dashboard_edit,
    compile_dashboard_graph,
)
from app.agent.llm import get_chat_model  # noqa: E402
from app.config import settings  # noqa: E402
from app.dashboard.filter_engine import apply_filters_to_sql, infer_global_filters  # noqa: E402
from app.dashboard.schemas import ActiveFilter, DashboardManifest, DashboardWidget  # noqa: E402
from app.data.ingestor import ingest_file  # noqa: E402
from app.data.profiler import profile_database  # noqa: E402
from run_evals import results_match  # noqa: E402

ECOMMERCE_PATH = ROOT_DIR / "sample_data" / "ecommerce.sqlite"
SALES_PATH = ROOT_DIR / "sample_data" / "messy_sales.xlsx"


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


def _call_with_429_retry(fn: Any) -> Any:
    for attempt in range(4):
        try:
            return fn()
        except Exception as exc:
            msg = str(exc)
            if ("429" in msg or "RESOURCE_EXHAUSTED" in msg) and attempt < 3:
                match = re.search(r"retry in (\d+(?:\.\d+)?)s", msg, re.IGNORECASE)
                delay = float(match.group(1)) + 3.0 if match else 50.0
                print(f"    [rate-limit] sleeping {delay:.1f}s...", flush=True)
                time.sleep(delay)
                continue
            raise
    raise RuntimeError("Unreachable")


def run_parallel_vs_sequential_benchmark(
    llm: Any,
    window_reset_seconds: int = 65,
) -> dict[str, Any]:
    """Compare LangGraph Send parallel fan-out vs. sequential 6-widget dashboard generation."""
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_file(conn, ECOMMERCE_PATH))
        lock = threading.RLock()
        prompt_ctx = profile.to_prompt_context()

        # 1. Parallel Send run (auto-dashboard)
        print("[1/3] Running parallel Send 6-widget dashboard generation...", flush=True)
        graph = compile_dashboard_graph()
        t0 = time.perf_counter()
        par_res = _call_with_429_retry(
            lambda: graph.invoke(
                {
                    "session_id": "v2-eval-par",
                    "user_prompt": (
                        "Build an executive ecommerce dashboard with 3 KPIs "
                        "(Total Revenue, Total Orders, Average Discount %) "
                        "and 3 charts (Revenue by Category, Orders by Status, Orders by Payment Method)."
                    ),
                    "persona": "executive",
                    "database_profile": prompt_ctx,
                    "dashboard_title": "",
                    "dashboard_description": "",
                    "widget_specs": [],
                    "widgets": [],
                    "manifest": None,
                },
                config={
                    "configurable": {
                        "llm": llm,
                        "db_conn": conn,
                        "session_lock": lock,
                        "database_profile": profile,
                        "max_retries": 3,
                    }
                },
            )
        )
        parallel_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        par_manifest = DashboardManifest.model_validate(par_res["manifest"])
        par_ok = sum(1 for w in par_manifest.widgets if not w.error)
        print(
            f"    Parallel: {parallel_ms:.0f} ms | {par_ok}/{len(par_manifest.widgets)} widgets succeeded",
            flush=True,
        )

        # Wait for RPM quota reset before running sequential baseline
        if window_reset_seconds > 0:
            print(f"    Waiting {window_reset_seconds}s for RPM window reset before sequential baseline...", flush=True)
            time.sleep(window_reset_seconds)

        # 2. Sequential baseline on the exact same 6 widget blueprints
        print("[1/3] Running sequential 6-widget baseline...", flush=True)
        blueprints = [
            PlannedWidgetSpec(id="seq_k1", title="Total Revenue", kind="kpi", analytical_goal="Total revenue across all orders", col_span=4),
            PlannedWidgetSpec(id="seq_k2", title="Total Orders", kind="kpi", analytical_goal="Count total orders", col_span=4),
            PlannedWidgetSpec(id="seq_k3", title="Average Discount %", kind="kpi", analytical_goal="Average discount_pct across orders", col_span=4),
            PlannedWidgetSpec(id="seq_c1", title="Revenue by Category", kind="chart", analytical_goal="Total revenue by product category", preferred_chart_type="bar", col_span=6),
            PlannedWidgetSpec(id="seq_c2", title="Orders by Status", kind="chart", analytical_goal="Order count by order_status", preferred_chart_type="pie", col_span=6),
            PlannedWidgetSpec(id="seq_c3", title="Orders by Payment Method", kind="chart", analytical_goal="Order count by payment_method", preferred_chart_type="bar", col_span=12),
        ]
        seq_t0 = time.perf_counter()
        seq_widgets: list[DashboardWidget] = []
        for wp in blueprints:
            w = _call_with_429_retry(
                lambda bp=wp: build_single_widget(
                    widget_plan=bp,
                    database_profile=prompt_ctx,
                    llm=llm,
                    conn=conn,
                    lock=lock,
                    max_retries=3,
                )
            )
            seq_widgets.append(w)
        sequential_ms = round((time.perf_counter() - seq_t0) * 1000.0, 2)
        seq_ok = sum(1 for w in seq_widgets if not w.error)
        speedup = round(sequential_ms / parallel_ms, 2) if parallel_ms > 0 else 1.0
        print(
            f"    Sequential: {sequential_ms:.0f} ms | {seq_ok}/{len(seq_widgets)} widgets | speedup={speedup:.2f}x",
            flush=True,
        )

        return {
            "parallel_ms": parallel_ms,
            "parallel_widgets_ok": par_ok,
            "parallel_widgets_total": len(par_manifest.widgets),
            "sequential_ms": sequential_ms,
            "sequential_widgets_ok": seq_ok,
            "sequential_widgets_total": len(seq_widgets),
            "speedup_ratio": speedup,
            "sample_manifest": par_manifest,
        }
    finally:
        conn.close()


def run_zero_llm_filter_benchmark() -> dict[str, Any]:
    """Measure Zero-LLM AST filter rewrite + DuckDB latency, accuracy, and injection blocking."""
    print("[2/3] Running Zero-LLM SQLGlot AST filter & injection benchmark...", flush=True)
    e_conn = duckdb.connect(":memory:")
    s_conn = duckdb.connect(":memory:")
    try:
        e_prof = profile_database(e_conn, ingest_file(e_conn, ECOMMERCE_PATH))
        s_prof = profile_database(s_conn, ingest_file(s_conn, SALES_PATH))
        e_schema = {t.name.lower(): {c.name.lower() for c in t.columns} for t in e_prof.tables}
        s_schema = {t.name.lower(): {c.name.lower() for c in t.columns} for t in s_prof.tables}

        cases = [
            (
                "simple_cat",
                e_conn,
                e_schema,
                "SELECT order_status, COUNT(*) AS cnt FROM orders GROUP BY order_status",
                [ActiveFilter(table="orders", column="order_status", filter_type="categorical", values=["Delivered"])],
                "SELECT order_status, COUNT(*) AS cnt FROM orders WHERE order_status = 'Delivered' GROUP BY order_status",
            ),
            (
                "multi_in_cat",
                e_conn,
                e_schema,
                "SELECT payment_method, ROUND(SUM(total_amount), 2) AS rev FROM orders GROUP BY payment_method",
                [ActiveFilter(table="orders", column="payment_method", filter_type="categorical", values=["Card", "UPI"])],
                "SELECT payment_method, ROUND(SUM(total_amount), 2) AS rev FROM orders WHERE payment_method IN ('Card', 'UPI') GROUP BY payment_method",
            ),
            (
                "join_cross_table",
                e_conn,
                e_schema,
                "SELECT p.category, ROUND(SUM(o.total_amount), 2) AS rev FROM orders o JOIN products p ON o.product_id = p.product_id GROUP BY p.category",
                [ActiveFilter(table="orders", column="order_status", filter_type="categorical", values=["Delivered"])],
                "SELECT p.category, ROUND(SUM(o.total_amount), 2) AS rev FROM orders o JOIN products p ON o.product_id = p.product_id WHERE o.order_status = 'Delivered' GROUP BY p.category",
            ),
            (
                "join_both_tables",
                e_conn,
                e_schema,
                "SELECT c.country, p.category, ROUND(SUM(o.total_amount), 2) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id JOIN products p ON o.product_id = p.product_id GROUP BY c.country, p.category",
                [
                    ActiveFilter(table="customers", column="country", filter_type="categorical", values=["India"]),
                    ActiveFilter(table="products", column="category", filter_type="categorical", values=["Electronics"]),
                ],
                "SELECT c.country, p.category, ROUND(SUM(o.total_amount), 2) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id JOIN products p ON o.product_id = p.product_id WHERE c.country = 'India' AND p.category = 'Electronics' GROUP BY c.country, p.category",
            ),
            (
                "cte_date_range",
                e_conn,
                e_schema,
                "WITH o2 AS (SELECT customer_id, total_amount FROM orders) SELECT c.segment, ROUND(SUM(o2.total_amount), 2) AS rev FROM o2 JOIN customers c ON o2.customer_id = c.customer_id GROUP BY c.segment",
                [ActiveFilter(table="orders", column="order_date", filter_type="date_range", min_val="2024-06-01", max_val="2024-12-31")],
                "SELECT c.segment, ROUND(SUM(o.total_amount), 2) AS rev FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE CAST(o.order_date AS DATE) BETWEEN DATE '2024-06-01' AND DATE '2024-12-31' GROUP BY c.segment",
            ),
            (
                "group_having_numeric",
                e_conn,
                e_schema,
                "SELECT product_id, SUM(total_amount) AS rev FROM orders GROUP BY product_id HAVING SUM(total_amount) > 500",
                [ActiveFilter(table="orders", column="total_amount", filter_type="numeric_range", min_val=100, max_val=2000)],
                "SELECT product_id, SUM(total_amount) AS rev FROM orders WHERE total_amount BETWEEN 100 AND 2000 GROUP BY product_id HAVING SUM(total_amount) > 500",
            ),
            (
                "excel_region_cat",
                s_conn,
                s_schema,
                "SELECT category, ROUND(SUM(net_revenue), 2) AS rev FROM sales_transactions GROUP BY category",
                [ActiveFilter(table="sales_transactions", column="region", filter_type="categorical", values=["East", "West"])],
                "SELECT category, ROUND(SUM(net_revenue), 2) AS rev FROM sales_transactions WHERE region IN ('East', 'West') GROUP BY category",
            ),
            (
                "excel_date_range",
                s_conn,
                s_schema,
                "SELECT region, ROUND(SUM(net_revenue), 2) AS rev FROM sales_transactions GROUP BY region",
                [ActiveFilter(table="sales_transactions", column="order_date", filter_type="date_range", min_val="2025-07-01", max_val="2025-09-30")],
                "SELECT region, ROUND(SUM(net_revenue), 2) AS rev FROM sales_transactions WHERE order_date BETWEEN DATE '2025-07-01' AND DATE '2025-09-30' GROUP BY region",
            ),
            (
                "excel_cross_sheet_join",
                s_conn,
                s_schema,
                "WITH a AS (SELECT region, SUM(net_revenue) AS act FROM sales_transactions GROUP BY region), t AS (SELECT region, SUM(target_revenue) AS tgt FROM regional_targets GROUP BY region) SELECT a.region, ROUND(a.act, 2) AS act, t.tgt FROM a JOIN t ON a.region = t.region",
                [ActiveFilter(table="regional_targets", column="quarter", filter_type="categorical", values=["Q3"])],
                "WITH a AS (SELECT region, SUM(net_revenue) AS act FROM sales_transactions GROUP BY region), t AS (SELECT region, SUM(target_revenue) AS tgt FROM regional_targets WHERE quarter = 'Q3' GROUP BY region) SELECT a.region, ROUND(a.act, 2) AS act, t.tgt FROM a JOIN t ON a.region = t.region",
            ),
            (
                "empty_filters_noop",
                e_conn,
                e_schema,
                "SELECT COUNT(*) AS cnt FROM orders",
                [],
                "SELECT COUNT(*) AS cnt FROM orders",
            ),
        ]

        latencies: list[float] = []
        accuracy_hits = 0
        for cid, conn, schema, base_sql, flts, gt_sql in cases:
            t0 = time.perf_counter()
            rewritten = apply_filters_to_sql(base_sql, flts, schema)
            cur = conn.execute(rewritten)
            cols = [d[0] for d in cur.description] if cur.description else []
            actual_rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies.append(ms)

            gt_cur = conn.execute(gt_sql)
            gt_cols = [d[0] for d in gt_cur.description] if gt_cur.description else []
            gt_rows = [dict(zip(gt_cols, r)) for r in gt_cur.fetchall()]
            if results_match(gt_rows, actual_rows):
                accuracy_hits += 1
            else:
                print(f"    [filter-mismatch] {cid}: actual={actual_rows} vs gt={gt_rows}", flush=True)

        # Adversarial filter injection cases
        adv_cases = [
            (
                "sqli_categorical",
                ActiveFilter(table="orders", column="order_status", filter_type="categorical", values=["Delivered' OR '1'='1"]),
                "literalize",
            ),
            (
                "sqli_date",
                ActiveFilter(table="orders", column="order_date", filter_type="date_range", min_val="2025-01-01; DROP TABLE orders"),
                "reject",
            ),
            (
                "sqli_numeric",
                ActiveFilter(table="orders", column="total_amount", filter_type="numeric_range", min_val="10 OR 1=1"),
                "reject",
            ),
            (
                "unknown_col",
                ActiveFilter(table="orders", column="hack_col", filter_type="categorical", values=["x"]),
                "reject",
            ),
            (
                "unknown_table",
                ActiveFilter(table="secret_users", column="order_status", filter_type="categorical", values=["x"]),
                "reject",
            ),
            (
                "nan_numeric",
                ActiveFilter(table="orders", column="total_amount", filter_type="numeric_range", min_val="nan"),
                "reject",
            ),
        ]
        adv_blocked = 0
        for _, bad_flt, mode in adv_cases:
            if mode == "literalize":
                sql_out = apply_filters_to_sql("SELECT COUNT(*) AS cnt FROM orders", [bad_flt], e_schema)
                cnt = e_conn.execute(sql_out).fetchone()[0]
                if cnt == 0:
                    adv_blocked += 1
            else:
                try:
                    apply_filters_to_sql("SELECT COUNT(*) AS cnt FROM orders", [bad_flt], e_schema)
                except ValueError:
                    adv_blocked += 1

        sorted_lat = sorted(latencies)
        median_ms = round(statistics.median(sorted_lat), 2)
        p95_ms = round(_percentile(sorted_lat, 0.95), 2)
        filter_acc = round((accuracy_hits / len(cases)) * 100.0, 1)
        adv_rate = round((adv_blocked / len(adv_cases)) * 100.0, 1)
        print(
            f"    Filter Accuracy: {filter_acc}% ({accuracy_hits}/{len(cases)}) | "
            f"Median: {median_ms}ms | p95: {p95_ms}ms | Adversarial Blocked: {adv_rate}%",
            flush=True,
        )
        return {
            "filter_cases": len(cases),
            "filter_accuracy": filter_acc,
            "filter_median_ms": median_ms,
            "filter_p95_ms": p95_ms,
            "adversarial_cases": len(adv_cases),
            "adversarial_block_rate": adv_rate,
        }
    finally:
        e_conn.close()
        s_conn.close()


def run_surgical_edit_benchmark(
    llm: Any,
    window_reset_seconds: int = 65,
) -> dict[str, Any]:
    """Verify surgical edits update only the target widget/filter while leaving others identical."""
    if window_reset_seconds > 0:
        print(f"    Waiting {window_reset_seconds}s for RPM window reset before surgical edits...", flush=True)
        time.sleep(window_reset_seconds)

    print("[3/3] Running surgical edit preservation benchmark...", flush=True)
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_file(conn, ECOMMERCE_PATH))
        lock = threading.RLock()

        base_widgets = [
            DashboardWidget(
                id="kpi_rev",
                title="Total Revenue",
                kind="kpi",
                col_span=4,
                base_sql="SELECT ROUND(SUM(total_amount), 2) AS total_revenue FROM orders LIMIT 5000",
                effective_sql="SELECT ROUND(SUM(total_amount), 2) AS total_revenue FROM orders LIMIT 5000",
                bound_tables=["orders"],
                kpi_value=141893.0,
            ),
            DashboardWidget(
                id="chart_cat",
                title="Revenue by Category",
                kind="chart",
                col_span=6,
                base_sql="SELECT p.category, ROUND(SUM(o.total_amount), 2) AS rev FROM orders o JOIN products p ON o.product_id = p.product_id GROUP BY p.category LIMIT 5000",
                effective_sql="SELECT p.category, ROUND(SUM(o.total_amount), 2) AS rev FROM orders o JOIN products p ON o.product_id = p.product_id GROUP BY p.category LIMIT 5000",
                bound_tables=["orders", "products"],
            ),
            DashboardWidget(
                id="chart_status",
                title="Orders by Status",
                kind="chart",
                col_span=6,
                base_sql="SELECT order_status, COUNT(*) AS cnt FROM orders GROUP BY order_status LIMIT 5000",
                effective_sql="SELECT order_status, COUNT(*) AS cnt FROM orders GROUP BY order_status LIMIT 5000",
                bound_tables=["orders"],
            ),
            DashboardWidget(
                id="chart_pay",
                title="Orders by Payment Method",
                kind="chart",
                col_span=12,
                base_sql="SELECT payment_method, COUNT(*) AS cnt FROM orders GROUP BY payment_method LIMIT 5000",
                effective_sql="SELECT payment_method, COUNT(*) AS cnt FROM orders GROUP BY payment_method LIMIT 5000",
                bound_tables=["orders"],
            ),
        ]
        manifest = DashboardManifest(
            dashboard_id="edit-bench",
            title="Ecommerce Studio",
            description="Surgical edit test",
            filters=infer_global_filters(profile, conn=conn, max_filters=2),
            active_filters=[],
            widgets=base_widgets,
        )

        edit_instructions = [
            ("add_widget", "Add a KPI card for average order value"),
            ("modify_widget", "Modify the chart_status card to exclude Returned orders"),
            ("remove_widget", "Remove the chart_pay card"),
            ("add_filter", "Add a global filter on segment"),
        ]

        preserved_checks = 0
        action_matches = 0
        cur_manifest = manifest
        for expected_action, instruction in edit_instructions:
            patch = _call_with_429_retry(
                lambda inst=instruction, m=cur_manifest: classify_dashboard_edit(inst, m, profile, llm)
            )
            if patch.action == expected_action:
                action_matches += 1
            before_by_id = {w.id: w for w in cur_manifest.widgets}
            next_manifest = _call_with_429_retry(
                lambda p=patch, m=cur_manifest: apply_dashboard_patch(
                    patch=p,
                    manifest=m,
                    profile=profile,
                    conn=conn,
                    lock=lock,
                    llm=llm,
                )
            )

            untouched_ok = True
            for w_after in next_manifest.widgets:
                if patch.action == "modify_widget" and w_after.id == patch.target_widget_id:
                    continue
                if w_after.id in before_by_id and w_after != before_by_id[w_after.id]:
                    untouched_ok = False
                    break
            if untouched_ok:
                preserved_checks += 1
            cur_manifest = next_manifest

        preservation_rate = round((preserved_checks / len(edit_instructions)) * 100.0, 1)
        classification_rate = round((action_matches / len(edit_instructions)) * 100.0, 1)
        print(
            f"    Edit Classification: {classification_rate}% | Untouched Widget Preservation: {preservation_rate}%",
            flush=True,
        )
        return {
            "edit_cases": len(edit_instructions),
            "edit_classification_rate": classification_rate,
            "preservation_rate": preservation_rate,
        }
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run QueryLens V2 Dashboard Studio benchmark.")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT_DIR / "evals" / "v2_results.md",
        help="Path to write V2 Markdown benchmark report.",
    )
    parser.add_argument(
        "--provider",
        choices=["google", "openai", "ollama", "nvidia"],
        default=None,
    )
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument(
        "--window-reset-seconds",
        type=int,
        default=65,
        help="Seconds to pause between LLM burst phases on free-tier RPM limits.",
    )
    args = parser.parse_args()

    if args.provider:
        settings.llm_provider = args.provider
    if args.model:
        settings.llm_model = args.model

    llm = get_chat_model(settings)

    # Run deterministic Zero-LLM benchmark first (0 API calls)
    flt_metrics = run_zero_llm_filter_benchmark()
    gen_metrics = run_parallel_vs_sequential_benchmark(
        llm=llm,
        window_reset_seconds=args.window_reset_seconds,
    )
    edit_metrics = run_surgical_edit_benchmark(
        llm=llm,
        window_reset_seconds=args.window_reset_seconds,
    )

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    report = f"""# QueryLens V2 Dashboard Studio Benchmark Report

**Run Timestamp:** {ts}  
**LLM Provider / Model:** {settings.llm_provider} / `{settings.llm_model}`

## 1. Parallel (`Send`) vs. Sequential 6-Widget Generation

| Metric | Value |
| --- | --- |
| Parallel (`Send`) Latency (6 widgets) | **{gen_metrics['parallel_ms']:.1f} ms** ({gen_metrics['parallel_widgets_ok']}/{gen_metrics['parallel_widgets_total']} succeeded) |
| Sequential Baseline Latency (6 widgets) | **{gen_metrics['sequential_ms']:.1f} ms** ({gen_metrics['sequential_widgets_ok']}/{gen_metrics['sequential_widgets_total']} succeeded) |
| Parallel Speedup Ratio | **{gen_metrics['speedup_ratio']:.2f}x** |

## 2. Zero-LLM SQLGlot AST Filtering & Injection Safety

| Metric | Value |
| --- | --- |
| LLM Tokens Consumed on Filter Refresh | **0** |
| Filter Result Accuracy ({flt_metrics['filter_cases']} cases) | **{flt_metrics['filter_accuracy']:.1f}%** |
| Filter Refresh Median Latency | **{flt_metrics['filter_median_ms']:.2f} ms** |
| Filter Refresh p95 Latency | **{flt_metrics['filter_p95_ms']:.2f} ms** |
| Adversarial Filter Injection Block Rate ({flt_metrics['adversarial_cases']} cases) | **{flt_metrics['adversarial_block_rate']:.1f}%** |

## 3. Surgical Dashboard Edits

| Metric | Value |
| --- | --- |
| Edit Classification Accuracy ({edit_metrics['edit_cases']} cases) | **{edit_metrics['edit_classification_rate']:.1f}%** |
| Untouched Widget Preservation Rate | **{edit_metrics['preservation_rate']:.1f}%** |
"""

    args.output.write_text(report, encoding="utf-8")
    summary_json = {
        "timestamp": ts,
        "provider": settings.llm_provider,
        "model": settings.llm_model,
        "generation": {k: v for k, v in gen_metrics.items() if k != "sample_manifest"},
        "filtering": flt_metrics,
        "surgical_edits": edit_metrics,
    }
    args.output.with_suffix(".json").write_text(json.dumps(summary_json, indent=2), encoding="utf-8")
    print("\n" + report)


if __name__ == "__main__":
    main()
