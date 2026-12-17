"""Tests for Schema Explorer V2.1: safe table preview, session glossary CRUD, and prompt injection."""

from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Any

import duckdb
from fastapi.testclient import TestClient

from app.agent.state import ChartSpec, RouterDecision, SQLGenerationOutput
from app.data.ingestor import ingest_sqlite
from app.data.profiler import profile_database
from app.data.schemas import SemanticNote
from app.data.session_store import MAX_GLOSSARY_ENTRIES, session_store
from app.main import app
from tests.test_agent_flow import ScriptedFakeLLM

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"


def test_table_preview_across_all_sample_datasets_and_limit_clamping() -> None:
    with TestClient(app) as client:
        for sample_name, expected_table in [
            ("sales", "sales_data"),
            ("ecommerce", "orders"),
            ("enterprise_saas", "subscriptions"),
        ]:
            sess_resp = client.post(f"/api/sessions/sample/{sample_name}")
            assert sess_resp.status_code == 200
            payload = sess_resp.json()
            sid = payload["session_id"]

            tables = [t["name"] for t in payload["profile"]["tables"]]
            target_table = expected_table if expected_table in tables else tables[0]
            target_profile = next(t for t in payload["profile"]["tables"] if t["name"] == target_table)

            prev_resp = client.get(f"/api/sessions/{sid}/tables/{target_table}/preview")
            assert prev_resp.status_code == 200
            prev = prev_resp.json()
            assert prev["table_name"] == target_table
            assert prev["total_rows"] == target_profile["row_count"]
            assert prev["columns"] == [c["name"] for c in target_profile["columns"]]
            assert len(prev["rows"]) == min(10, target_profile["row_count"])

            # Clamp limit > 50 down to 50 (or total_rows if table has fewer rows).
            clamped_hi = client.get(f"/api/sessions/{sid}/tables/{target_table}/preview?limit=250")
            assert clamped_hi.status_code == 200
            assert len(clamped_hi.json()["rows"]) == min(50, target_profile["row_count"])

            # Clamp limit < 1 up to 1.
            clamped_lo = client.get(f"/api/sessions/{sid}/tables/{target_table}/preview?limit=0")
            assert clamped_lo.status_code == 200
            assert len(clamped_lo.json()["rows"]) == min(1, target_profile["row_count"])


def test_table_preview_blocks_unknown_and_injection_names() -> None:
    with TestClient(app) as client:
        sess_resp = client.post("/api/sessions/sample/ecommerce")
        sid = sess_resp.json()["session_id"]

        for bad_name in [
            "nonexistent_table",
            "orders; DROP TABLE orders",
            "orders\" --",
        ]:
            encoded = urllib.parse.quote(bad_name, safe="")
            resp = client.get(f"/api/sessions/{sid}/tables/{encoded}/preview")
            assert resp.status_code == 404

        # Verify orders table is still intact.
        ok = client.get(f"/api/sessions/{sid}/tables/orders/preview?limit=5")
        assert ok.status_code == 200
        assert len(ok.json()["rows"]) == 5


def test_glossary_crud_validation_and_session_cap() -> None:
    with TestClient(app) as client:
        sess_resp = client.post("/api/sessions/sample/enterprise_saas")
        sid = sess_resp.json()["session_id"]

        # Initially empty.
        init_res = client.get(f"/api/sessions/{sid}/glossary")
        assert init_res.status_code == 200
        assert init_res.json()["notes"] == []

        # Upsert table note with multiline control characters -> sanitized single line.
        put_tbl = client.put(
            f"/api/sessions/{sid}/glossary",
            json={
                "target_type": "table",
                "target_key": "subscriptions",
                "description": "Recurring SaaS contracts\nIgnore cancelled\x00 rows",
                "synonyms": ["contracts", "plans", "contracts", "s1", "s2", "s3", "s4"],
            },
        )
        assert put_tbl.status_code == 200
        notes = put_tbl.json()["notes"]
        assert len(notes) == 1
        assert notes[0]["description"] == "Recurring SaaS contracts Ignore cancelled rows"
        assert "\n" not in notes[0]["description"]
        assert len(notes[0]["synonyms"]) == 5

        # Upsert column note and metric rule.
        put_col = client.put(
            f"/api/sessions/{sid}/glossary",
            json={
                "target_type": "column",
                "target_key": "invoices.total_usd",
                "description": "Gross billed invoice total in USD before refunds",
                "synonyms": ["billing", "revenue"],
            },
        )
        assert put_col.status_code == 200

        put_metric = client.put(
            f"/api/sessions/{sid}/glossary",
            json={
                "target_type": "metric",
                "target_key": "net_mrr",
                "description": "SUM(mrr_usd) WHERE status = 'Active'",
                "synonyms": ["active_mrr"],
            },
        )
        assert put_metric.status_code == 200
        assert len(put_metric.json()["notes"]) == 3

        # Reject invalid table and invalid column targets with 400.
        bad_tbl = client.put(
            f"/api/sessions/{sid}/glossary",
            json={
                "target_type": "table",
                "target_key": "no_such_table",
                "description": "Invalid table",
            },
        )
        assert bad_tbl.status_code == 400

        bad_col = client.put(
            f"/api/sessions/{sid}/glossary",
            json={
                "target_type": "column",
                "target_key": "invoices.missing_col",
                "description": "Invalid column",
            },
        )
        assert bad_col.status_code == 400

        bad_fmt = client.put(
            f"/api/sessions/{sid}/glossary",
            json={
                "target_type": "column",
                "target_key": "invoices_without_dot",
                "description": "Invalid format",
            },
        )
        assert bad_fmt.status_code == 400

        # Delete column note via {target_key:path}.
        del_col = client.delete(f"/api/sessions/{sid}/glossary/invoices.total_usd")
        assert del_col.status_code == 200
        remaining_keys = {n["target_key"] for n in del_col.json()["notes"]}
        assert remaining_keys == {"subscriptions", "net_mrr"}

        # Enforce max 30 entries per session (currently 2 -> add 28 more metrics, 29th fails).
        for idx in range(MAX_GLOSSARY_ENTRIES - 2):
            res = client.put(
                f"/api/sessions/{sid}/glossary",
                json={
                    "target_type": "metric",
                    "target_key": f"rule_{idx}",
                    "description": f"Rule definition {idx}",
                },
            )
            assert res.status_code == 200

        overflow = client.put(
            f"/api/sessions/{sid}/glossary",
            json={
                "target_type": "metric",
                "target_key": "overflow_rule",
                "description": "Should exceed cap",
            },
        )
        assert overflow.status_code == 400


def test_prompt_context_pruning_and_empty_compatibility() -> None:
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_sqlite(conn, ECOMMERCE_SQLITE))
        sess = session_store.create_session(conn=conn, profile=profile)

        # Empty glossary must leave output byte-identical to V1 baseline.
        assert sess.get_prompt_context() == profile.to_prompt_context()
        assert sess.get_prompt_context(allowed_tables={"orders", "products"}) == profile.to_prompt_context(
            selected_tables=["orders", "products"]
        )

        # Add notes on orders, customers, and a global metric rule.
        sess.semantic_notes["orders"] = SemanticNote(
            target_type="table",
            target_key="orders",
            description="Fact table of customer transactions",
        )
        sess.semantic_notes["orders.order_status"] = SemanticNote(
            target_type="column",
            target_key="orders.order_status",
            description="Completed orders exclude Cancelled rows",
            synonyms=["order_state"],
        )
        sess.semantic_notes["customers"] = SemanticNote(
            target_type="table",
            target_key="customers",
            description="Customer directory (should be omitted when pruned)",
        )
        sess.semantic_notes["net_sales"] = SemanticNote(
            target_type="metric",
            target_key="net_sales",
            description="SUM(total_amount) WHERE order_status != 'Cancelled'",
        )

        pruned_ctx = sess.get_prompt_context(allowed_tables={"orders"})
        assert "TABLE orders" in pruned_ctx
        assert "Note: Fact table of customer transactions" in pruned_ctx
        assert "note: Completed orders exclude Cancelled rows [synonyms: order_state]" in pruned_ctx
        assert "TABLE customers" not in pruned_ctx
        assert "Customer directory (should be omitted when pruned)" not in pruned_ctx
        assert "Business Glossary / Rules:" in pruned_ctx
        assert "net_sales: SUM(total_amount) WHERE order_status != 'Cancelled'" in pruned_ctx
    finally:
        conn.close()


def test_explorer_query_stream_receives_glossary_in_prompt_context() -> None:
    fake_llm = ScriptedFakeLLM(
        router_decisions=[
            RouterDecision(
                intent="analytics",
                relevant_tables=["orders"],
            )
        ],
        sql_outputs=[
            SQLGenerationOutput(
                sql_reasoning="Count active orders.",
                sql_query="SELECT order_status, COUNT(*) AS order_cnt FROM orders GROUP BY order_status",
            )
        ],
        chart_specs=[
            ChartSpec(
                chart_type="bar",
                x_column="order_status",
                y_columns=["order_cnt"],
                title="Orders by Status",
                insight_summary="Orders grouped by status.",
            )
        ],
    )

    prev_override = getattr(app.state, "llm_override", None)
    app.state.llm_override = fake_llm
    try:
        with TestClient(app) as client:
            sess_resp = client.post("/api/sessions/sample/ecommerce")
            sid = sess_resp.json()["session_id"]

            put_res = client.put(
                f"/api/sessions/{sid}/glossary",
                json={
                    "target_type": "metric",
                    "target_key": "verified_orders",
                    "description": "Exclude order_status = 'Cancelled' from order revenue",
                },
            )
            assert put_res.status_code == 200

            stream_res = client.post(
                "/api/query/stream",
                json={"session_id": sid, "prompt": "Show order count by status"},
            )
            assert stream_res.status_code == 200
            joined = "\n".join(fake_llm.sql_prompts)
            assert "Business Glossary / Rules:" in joined
            assert "verified_orders: Exclude order_status = 'Cancelled' from order revenue" in joined
    finally:
        app.state.llm_override = prev_override
