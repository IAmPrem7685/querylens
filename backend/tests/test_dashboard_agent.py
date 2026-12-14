"""Sprint 1 tests for parallel LangGraph dashboard generation, EXPLAIN retry, edits, and V2 API."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import duckdb
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.agent.dashboard_graph import (
    DashboardPlanOutput,
    PlannedWidgetSpec,
    apply_dashboard_patch,
    build_single_widget,
    compile_dashboard_graph,
)
from app.agent.state import ChartSpec, SQLGenerationOutput
from app.api.rate_limit import SlidingWindowRateLimiter
from app.dashboard.schemas import DashboardManifest, DashboardPatchOp
from app.data.ingestor import ingest_sqlite
from app.data.profiler import profile_database
from app.main import app

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"


class ThreadSafeDashboardFakeLLM:
    """Thread-safe fake LLM supporting parallel Send workers via structured output dispatching."""

    def __init__(
        self,
        plan: DashboardPlanOutput | None = None,
        patch_ops: list[DashboardPatchOp] | None = None,
        broken_once_goal_keyword: str | None = None,
        always_broken_goal_keyword: str | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.plan = plan
        self.patch_ops = list(patch_ops or [])
        self.broken_once_goal_keyword = broken_once_goal_keyword
        self.always_broken_goal_keyword = always_broken_goal_keyword
        self._broken_once_fired: set[str] = set()

    def with_structured_output(self, schema: type[BaseModel]) -> Any:
        parent = self

        class _Runner:
            def invoke(self, messages: list[Any], **kwargs: Any) -> Any:
                prompt_text = "\n".join(str(getattr(m, "content", m)) for m in messages)
                with parent._lock:
                    if schema is DashboardPlanOutput:
                        assert parent.plan is not None
                        return parent.plan
                    if schema is DashboardPatchOp:
                        return parent.patch_ops.pop(0)
                    if schema is SQLGenerationOutput:
                        if (
                            parent.always_broken_goal_keyword
                            and parent.always_broken_goal_keyword in prompt_text
                        ):
                            return SQLGenerationOutput(
                                sql_query="SELECT definitely_missing_col FROM orders",
                                sql_reasoning="Always broken SQL.",
                            )
                        if (
                            parent.broken_once_goal_keyword
                            and parent.broken_once_goal_keyword in prompt_text
                            and parent.broken_once_goal_keyword not in parent._broken_once_fired
                        ):
                            parent._broken_once_fired.add(parent.broken_once_goal_keyword)
                            return SQLGenerationOutput(
                                sql_query="SELECT bad_col_name FROM orders",
                                sql_reasoning="First broken SQL caught by EXPLAIN.",
                            )

                        if "Total Revenue" in prompt_text or "total_amount" in prompt_text and "KPI" in prompt_text:
                            return SQLGenerationOutput(
                                sql_query="SELECT ROUND(SUM(total_amount), 2) AS total_revenue FROM orders",
                                sql_reasoning="Total order revenue.",
                            )
                        if "Total Orders" in prompt_text or "order count" in prompt_text.lower() and "KPI" in prompt_text:
                            return SQLGenerationOutput(
                                sql_query="SELECT COUNT(*) AS total_orders FROM orders",
                                sql_reasoning="Total orders.",
                            )
                        if "Average Order Value" in prompt_text or "average order value" in prompt_text.lower():
                            return SQLGenerationOutput(
                                sql_query="SELECT ROUND(AVG(total_amount), 2) AS avg_order_value FROM orders",
                                sql_reasoning="Average order value.",
                            )
                        if "Discount" in prompt_text:
                            return SQLGenerationOutput(
                                sql_query="SELECT ROUND(AVG(discount_pct), 2) AS avg_discount FROM orders",
                                sql_reasoning="Average discount.",
                            )
                        if "Category" in prompt_text or "category" in prompt_text:
                            return SQLGenerationOutput(
                                sql_query=(
                                    "SELECT p.category, ROUND(SUM(o.total_amount), 2) AS revenue "
                                    "FROM orders o JOIN products p ON o.product_id = p.product_id "
                                    "GROUP BY p.category ORDER BY revenue DESC"
                                ),
                                sql_reasoning="Revenue by category.",
                            )
                        if "Payment" in prompt_text or "payment" in prompt_text:
                            return SQLGenerationOutput(
                                sql_query=(
                                    "SELECT payment_method, COUNT(*) AS order_count "
                                    "FROM orders GROUP BY payment_method ORDER BY order_count DESC"
                                ),
                                sql_reasoning="Orders by payment method.",
                            )
                        return SQLGenerationOutput(
                            sql_query=(
                                "SELECT order_status, COUNT(*) AS order_count "
                                "FROM orders GROUP BY order_status ORDER BY order_count DESC"
                            ),
                            sql_reasoning="Orders by status.",
                        )

                    if schema is ChartSpec:
                        if "category" in prompt_text:
                            return ChartSpec(
                                chart_type="bar",
                                x_column="category",
                                y_columns=["revenue"],
                                title="Revenue by Category",
                                insight_summary="Electronics leads revenue.",
                            )
                        if "payment_method" in prompt_text:
                            return ChartSpec(
                                chart_type="pie",
                                x_column="payment_method",
                                y_columns=["order_count"],
                                title="Orders by Payment Method",
                                insight_summary="Balanced payment mix.",
                            )
                        return ChartSpec(
                            chart_type="bar",
                            x_column="order_status",
                            y_columns=["order_count"],
                            title="Orders by Status",
                            insight_summary="Delivered orders lead.",
                        )
                raise ValueError(f"Unexpected schema: {schema}")

        return _Runner()

    def invoke(self, messages: list[Any], **kwargs: Any) -> Any:
        class _Resp:
            content = "Grounded narrative summary."

        return _Resp()


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((ev, json.loads("\n".join(data_lines))))
    return events


def test_parallel_dashboard_send_explain_retry_and_partial_failure() -> None:
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_sqlite(conn, ECOMMERCE_SQLITE))
        lock = threading.RLock()

        plan = DashboardPlanOutput(
            title="Ecommerce Executive Dashboard",
            description="Parallel test plan",
            planned_widgets=[
                PlannedWidgetSpec(id="kpi_rev", title="Total Revenue", kind="kpi", analytical_goal="Total Revenue", col_span=4),
                PlannedWidgetSpec(id="kpi_orders", title="Total Orders", kind="kpi", analytical_goal="Total Orders", col_span=4),
                PlannedWidgetSpec(id="kpi_broken", title="Broken KPI", kind="kpi", analytical_goal="Broken KPI metric", col_span=4),
                PlannedWidgetSpec(id="chart_cat", title="Revenue by Category", kind="chart", analytical_goal="Category revenue", col_span=6),
                PlannedWidgetSpec(id="chart_pay", title="Payment Breakdown", kind="chart", analytical_goal="Payment orders", col_span=6),
            ],
        )
        fake_llm = ThreadSafeDashboardFakeLLM(
            plan=plan,
            broken_once_goal_keyword="Payment orders",
            always_broken_goal_keyword="Broken KPI metric",
        )

        graph = compile_dashboard_graph()
        res = graph.invoke(
            {
                "session_id": "dash-test",
                "user_prompt": "Executive ecommerce overview",
                "persona": "executive",
                "database_profile": profile.to_prompt_context(),
                "dashboard_title": "",
                "dashboard_description": "",
                "widget_specs": [],
                "widgets": [],
                "manifest": None,
            },
            config={
                "configurable": {
                    "llm": fake_llm,
                    "db_conn": conn,
                    "session_lock": lock,
                    "database_profile": profile,
                    "max_retries": 3,
                }
            },
        )

        manifest = DashboardManifest.model_validate(res["manifest"])
        assert [w.id for w in manifest.widgets] == [
            "kpi_rev",
            "kpi_orders",
            "kpi_broken",
            "chart_cat",
            "chart_pay",
        ]
        # Partial failure: kpi_broken failed gracefully after 3 retries without aborting others
        assert manifest.widgets[2].error is not None
        assert manifest.widgets[2].retry_count == 3
        # Valid widgets succeeded; chart_pay recovered from EXPLAIN error on retry
        assert manifest.widgets[0].kpi_value is not None
        assert manifest.widgets[3].plotly_figure is not None
        assert manifest.widgets[4].error is None
        assert manifest.widgets[4].retry_count == 1
        assert len(manifest.filters) == 4

        # Surgical edits: add_widget & remove_widget preserve untouched widgets identically
        add_patch = DashboardPatchOp(action="add_widget", instruction="Add KPI for average order value")
        after_add = apply_dashboard_patch(add_patch, manifest, profile, conn, lock, fake_llm)
        assert len(after_add.widgets) == 6
        assert after_add.widgets[0] == manifest.widgets[0]
        assert after_add.widgets[3] == manifest.widgets[3]
        assert after_add.widgets[-1].kind == "kpi"

        rm_patch = DashboardPatchOp(action="remove_widget", target_widget_id="kpi_broken", instruction="Remove broken card")
        after_rm = apply_dashboard_patch(rm_patch, after_add, profile, conn, lock, fake_llm)
        assert len(after_rm.widgets) == 5
        assert all(w.id != "kpi_broken" for w in after_rm.widgets)
    finally:
        conn.close()


def test_v2_dashboard_endpoints_filter_pin_explain_deepdive_and_rate_limit() -> None:
    plan = DashboardPlanOutput(
        title="Auto Ecommerce Studio",
        description="Auto-generated executive studio",
        planned_widgets=[
            PlannedWidgetSpec(id="kpi_rev", title="Total Revenue", kind="kpi", analytical_goal="Total Revenue", col_span=4),
            PlannedWidgetSpec(id="chart_cat", title="Revenue by Category", kind="chart", analytical_goal="Category revenue", col_span=6),
            PlannedWidgetSpec(id="chart_status", title="Orders by Status", kind="chart", analytical_goal="Order status counts", col_span=6),
        ],
    )
    fake_llm = ThreadSafeDashboardFakeLLM(
        plan=plan,
        patch_ops=[
            DashboardPatchOp(action="add_widget", instruction="Add a KPI for average order value"),
        ],
    )

    app.state.llm_override = fake_llm
    app.state.rate_limit_bypass = True
    try:
        with TestClient(app) as client:
            sid = client.post("/api/sessions/sample/ecommerce").json()["session_id"]

            # 1. Auto-generate dashboard SSE
            auto_resp = client.post(
                "/api/dashboard/auto/stream",
                json={"session_id": sid, "persona": "executive"},
            )
            assert auto_resp.status_code == 200
            evs = _parse_sse(auto_resp.text)
            ev_names = [name for name, _ in evs]
            assert "plan_ready" in ev_names
            assert "widget_ready" in ev_names
            assert ev_names[-1] == "dashboard_ready"
            assert len(evs[-1][1]["widgets"]) == 3

            # 2. Zero-LLM deterministic filter refresh
            flt_resp = client.post(
                "/api/dashboard/filter",
                json={
                    "session_id": sid,
                    "active_filters": [
                        {
                            "table": "orders",
                            "column": "order_status",
                            "filter_type": "categorical",
                            "values": ["Delivered"],
                            "source": "global",
                        }
                    ],
                },
            )
            assert flt_resp.status_code == 200
            flt_data = flt_resp.json()
            assert flt_data["llm_tokens"] == 0
            assert flt_data["elapsed_ms"] < 100.0
            assert len(flt_data["refreshed_widget_ids"]) == 3

            # 3. Surgical edit SSE preserves existing cards
            edit_resp = client.post(
                "/api/dashboard/edit/stream",
                json={"session_id": sid, "instruction": "Add a KPI for average order value"},
            )
            assert edit_resp.status_code == 200
            edit_evs = _parse_sse(edit_resp.text)
            assert edit_evs[-1][0] == "dashboard_ready"
            assert len(edit_evs[-1][1]["widgets"]) == 4

            # 4. Explain point (deterministic drivers + narrative)
            exp_resp = client.post(
                "/api/dashboard/explain-point",
                json={"session_id": sid, "widget_id": "chart_cat", "selected_x": "Electronics"},
            )
            assert exp_resp.status_code == 200
            assert len(exp_resp.json()["drivers"]) == 3

            # 5. Deep-dive bridge (does not mutate dashboard)
            dd_resp = client.post(
                "/api/dashboard/deep-dive",
                json={"session_id": sid, "widget_id": "chart_cat"},
            )
            assert dd_resp.status_code == 200
            assert "Delivered" in dd_resp.json()["result"]["sql_query"]

            # 6. Pin Explorer chart bridge
            pin_resp = client.post(
                "/api/dashboard/pin",
                json={
                    "session_id": sid,
                    "title": "Pinned Payment Count",
                    "sql_query": "SELECT payment_method, COUNT(*) AS cnt FROM orders GROUP BY payment_method",
                    "chart_spec": {
                        "chart_type": "bar",
                        "x_column": "payment_method",
                        "y_columns": ["cnt"],
                        "title": "Pinned Payment Count",
                        "insight_summary": "Pinned chart.",
                    },
                    "result_columns": ["payment_method", "cnt"],
                    "result_rows": [{"payment_method": "Card", "cnt": 50}],
                    "row_count": 1,
                },
            )
            assert pin_resp.status_code == 200
            assert len(pin_resp.json()["manifest"]["widgets"]) == 5

            # 7. Rate limiter + X-LLM-API-Key BYOK override
            limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=3600)
            app.state.rate_limiter = limiter
            app.state.rate_limit_bypass = False
            app.state.rate_limit_enforce_with_mock = True

            r1 = client.post("/api/dashboard/auto/stream", json={"session_id": sid, "persona": "executive"})
            r2 = client.post("/api/dashboard/auto/stream", json={"session_id": sid, "persona": "executive"})
            r3 = client.post("/api/dashboard/auto/stream", json={"session_id": sid, "persona": "executive"})
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert r3.status_code == 429

            # Providing X-LLM-API-Key bypasses demo IP quota
            r4_byok = client.post(
                "/api/dashboard/auto/stream",
                json={"session_id": sid, "persona": "executive"},
                headers={"X-LLM-API-Key": "user-provided-test-key"},
            )
            assert r4_byok.status_code == 200
    finally:
        app.state.llm_override = None
        app.state.rate_limit_bypass = False
        app.state.rate_limit_enforce_with_mock = False
        if hasattr(app.state, "rate_limiter"):
            delattr(app.state, "rate_limiter")
