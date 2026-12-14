"""Phase 4 tests for FastAPI routes, session isolation, SSE streaming, and CSV export."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.agent.state import ChartSpec, RouterDecision, SQLGenerationOutput
from app.main import app
from tests.test_agent_flow import ScriptedFakeLLM

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
MESSY_XLSX = SAMPLE_DIR / "messy_sales.xlsx"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"


def _parse_sse_events(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_sample_loader_and_connect_endpoints() -> None:
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").json() == {"status": "ok"}

        # 1. Sample loader: ecommerce
        resp = client.post("/api/sessions/sample/ecommerce")
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"]
        assert {t["name"] for t in data["profile"]["tables"]} == {
            "customers",
            "orders",
            "products",
        }
        assert len(data["suggested_prompts"]) >= 2

        # 2. Sample loader: enterprise_saas (6 tables) & unknown sample -> 404
        saas_resp = client.post("/api/sessions/sample/enterprise_saas")
        assert saas_resp.status_code == 200
        assert {t["name"] for t in saas_resp.json()["profile"]["tables"]} == {
            "accounts",
            "invoices",
            "product_usage_monthly",
            "sales_reps",
            "subscriptions",
            "support_tickets",
        }
        assert client.post("/api/sessions/sample/nonexistent").status_code == 404

        # 3. Connect via sqlite URI
        uri = f"sqlite:///{ECOMMERCE_SQLITE.resolve()}"
        conn_resp = client.post("/api/sessions/connect", json={"uri": uri})
        assert conn_resp.status_code == 200
        assert conn_resp.json()["profile"]["source_type"] == "sqlite"

        # 4. Invalid URI rejected
        assert client.post("/api/sessions/connect", json={"uri": "ftp://invalid"}).status_code == 400


def test_upload_excel_and_csv(tmp_path: Path) -> None:
    with TestClient(app) as client:
        with MESSY_XLSX.open("rb") as f:
            resp = client.post(
                "/api/sessions/upload",
                files={"file": ("messy_sales.xlsx", f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["profile"]["source_type"] == "excel"
        assert {t["name"] for t in body["profile"]["tables"]} == {
            "sales_transactions",
            "regional_targets",
        }

        csv_file = tmp_path / "employees.csv"
        csv_file.write_text(
            "employee_name,department,salary,hire_date\n"
            "Alice,Engineering,$120000,2023-02-01\n"
            "Bob,Sales,$85000,2024-05-10\n"
            "Carol,Engineering,$135000,2022-11-15\n",
            encoding="utf-8",
        )
        with csv_file.open("rb") as f:
            csv_resp = client.post(
                "/api/sessions/upload",
                files={"file": ("employees.csv", f, "text/csv")},
            )
        assert csv_resp.status_code == 200
        csv_body = csv_resp.json()
        assert csv_body["profile"]["tables"][0]["row_count"] == 3
        joined_suggestions = " ".join(csv_body["suggested_prompts"]).lower()
        assert "salary" in joined_suggestions
        assert "department" in joined_suggestions

        # Unsupported extension -> 400
        bad_resp = client.post(
            "/api/sessions/upload",
            files={"file": ("bad.txt", b"hello", "text/plain")},
        )
        assert bad_resp.status_code == 400


def test_sse_streaming_with_retry_followup_rechart_and_csv_export() -> None:
    fake_llm = ScriptedFakeLLM(
        router_decisions=[
            RouterDecision(intent="analytics", relevant_tables=["orders", "products"]),
            RouterDecision(intent="analytics", relevant_tables=[]),
        ],
        sql_outputs=[
            # Turn 1, attempt 1: bad column triggers retry_triggered
            SQLGenerationOutput(
                sql_query="SELECT bad_category, SUM(total_amount) AS rev FROM orders GROUP BY bad_category",
                sql_reasoning="Broken initial SQL",
            ),
            # Turn 1, attempt 2: recovers
            SQLGenerationOutput(
                sql_query=(
                    "SELECT p.category, ROUND(SUM(o.total_amount), 2) AS total_revenue "
                    "FROM orders o JOIN products p ON o.product_id = p.product_id "
                    "GROUP BY p.category ORDER BY total_revenue DESC"
                ),
                sql_reasoning="Corrected join with products table.",
            ),
            # Turn 2 follow-up
            SQLGenerationOutput(
                sql_query=(
                    "SELECT p.category, ROUND(SUM(o.total_amount), 2) AS total_revenue "
                    "FROM orders o JOIN products p ON o.product_id = p.product_id "
                    "WHERE o.order_status = 'Delivered' "
                    "GROUP BY p.category ORDER BY total_revenue DESC"
                ),
                sql_reasoning="Filtered prior query to Delivered orders.",
            ),
        ],
        chart_specs=[
            ChartSpec(
                chart_type="bar",
                x_column="category",
                y_columns=["total_revenue"],
                title="Revenue by Category",
                insight_summary="Electronics leads total revenue.",
            ),
            ChartSpec(
                chart_type="bar",
                x_column="category",
                y_columns=["total_revenue"],
                title="Delivered Revenue by Category",
                insight_summary="Electronics leads delivered revenue.",
            ),
        ],
    )

    app.state.llm_override = fake_llm
    try:
        with TestClient(app) as client:
            sess_resp = client.post("/api/sessions/sample/ecommerce")
            assert sess_resp.status_code == 200
            session_id = sess_resp.json()["session_id"]

            # Turn 1 SSE stream
            stream_resp = client.post(
                "/api/query/stream",
                json={"session_id": session_id, "prompt": "Total revenue by category"},
            )
            assert stream_resp.status_code == 200
            events = _parse_sse_events(stream_resp.text)
            event_names = [name for name, _ in events]

            assert event_names[0] == "node_start"
            assert "sql_generated" in event_names
            assert "retry_triggered" in event_names
            assert event_names[-1] == "result_ready"

            result_payload = events[-1][1]
            assert result_payload["retry_count"] == 1
            assert result_payload["row_count"] == 3
            assert result_payload["plotly_figure"]["data"][0]["type"] == "bar"

            # Rechart endpoint switches bar -> pie on latest results
            rechart_resp = client.post(
                f"/api/sessions/{session_id}/rechart",
                json={
                    "chart_spec": {
                        "chart_type": "pie",
                        "x_column": "category",
                        "y_columns": ["total_revenue"],
                        "title": "Category Revenue Share",
                        "insight_summary": "Pie view.",
                    }
                },
            )
            assert rechart_resp.status_code == 200
            assert rechart_resp.json()["plotly_figure"]["data"][0]["type"] == "pie"

            # CSV export endpoint returns exact query result
            csv_resp = client.get(f"/api/sessions/{session_id}/export.csv")
            assert csv_resp.status_code == 200
            assert "text/csv" in csv_resp.headers["content-type"]
            csv_lines = csv_resp.text.strip().splitlines()
            assert csv_lines[0] == "category,total_revenue"
            assert len(csv_lines) == 4

            # Turn 2 follow-up stream uses session chat_history
            followup_resp = client.post(
                "/api/query/stream",
                json={"session_id": session_id, "prompt": "filter to Delivered orders"},
            )
            assert followup_resp.status_code == 200
            followup_events = _parse_sse_events(followup_resp.text)
            assert followup_events[-1][0] == "result_ready"
            assert "Delivered" in followup_events[-1][1]["sql_query"]
    finally:
        app.state.llm_override = None


def test_sse_emits_error_when_retries_exhausted() -> None:
    fake_llm = ScriptedFakeLLM(
        router_decisions=[RouterDecision(intent="analytics", relevant_tables=["orders"])],
        sql_outputs=[
            SQLGenerationOutput(sql_query="SELECT nope_1 FROM orders", sql_reasoning="1"),
            SQLGenerationOutput(sql_query="SELECT nope_2 FROM orders", sql_reasoning="2"),
            SQLGenerationOutput(sql_query="SELECT nope_3 FROM orders", sql_reasoning="3"),
        ],
    )
    app.state.llm_override = fake_llm
    try:
        with TestClient(app) as client:
            session_id = client.post("/api/sessions/sample/ecommerce").json()["session_id"]
            resp = client.post(
                "/api/query/stream",
                json={"session_id": session_id, "prompt": "Broken query"},
            )
            assert resp.status_code == 200
            events = _parse_sse_events(resp.text)
            assert events[-1][0] == "error"
            assert events[-1][1]["retry_count"] == 3
    finally:
        app.state.llm_override = None
