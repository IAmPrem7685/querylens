"""Phase 3 unit tests for deterministic ChartSpec validation and Plotly JSON generation."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from app.agent.chart_builder import build_plotly_figure
from app.agent.graph import compile_agent_graph
from app.agent.state import ChartSpec, RouterDecision, SQLGenerationOutput, create_initial_state
from app.data.ingestor import ingest_sqlite
from app.data.profiler import profile_database
from tests.test_agent_flow import ScriptedFakeLLM

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"


def test_bar_chart_grouped_and_sorted() -> None:
    rows = [
        {"region": "North", "category": "Electronics", "revenue": 120.0},
        {"region": "South", "category": "Electronics", "revenue": 250.0},
        {"region": "North", "category": "Furniture", "revenue": 80.0},
        {"region": "South", "category": "Furniture", "revenue": 140.0},
    ]
    spec = ChartSpec(
        chart_type="bar",
        x_column="region",
        y_columns=["revenue"],
        color_column="category",
        title="Revenue by Region and Category",
        sort_by="revenue desc",
        insight_summary="South leads in both categories.",
    )
    fig, resolved = build_plotly_figure(spec, ["region", "category", "revenue"], rows)
    assert resolved.chart_type == "bar"
    assert fig["layout"]["barmode"] == "group"
    assert len(fig["data"]) == 2
    assert {trace["name"] for trace in fig["data"]} == {"Electronics", "Furniture"}
    assert json.dumps(fig)  # strictly JSON-serializable


def test_line_and_scatter_charts() -> None:
    rows = [
        {"month": "2025-01", "revenue": 1000.0, "cost": 600.0},
        {"month": "2025-02", "revenue": 1400.0, "cost": 750.0},
        {"month": "2025-03", "revenue": 1800.0, "cost": 900.0},
    ]
    line_spec = ChartSpec(
        chart_type="line",
        x_column="month",
        y_columns=["revenue", "cost"],
        title="Monthly Revenue vs Cost",
        insight_summary="Both revenue and cost rose steadily.",
    )
    fig_line, resolved_line = build_plotly_figure(line_spec, ["month", "revenue", "cost"], rows)
    assert resolved_line.chart_type == "line"
    assert len(fig_line["data"]) == 2
    assert all(t["type"] == "scatter" and t["mode"] == "lines+markers" for t in fig_line["data"])

    scatter_spec = ChartSpec(
        chart_type="scatter",
        x_column="cost",
        y_columns=["revenue"],
        title="Cost vs Revenue",
        insight_summary="Strong positive linear relationship.",
    )
    fig_scatter, resolved_scatter = build_plotly_figure(
        scatter_spec, ["month", "revenue", "cost"], rows
    )
    assert resolved_scatter.chart_type == "scatter"
    assert fig_scatter["data"][0]["type"] == "scatter"
    assert fig_scatter["data"][0]["mode"] == "markers"


def test_pie_histogram_and_heatmap_charts() -> None:
    pie_rows = [
        {"category": "Electronics", "revenue": 101267.5},
        {"category": "Furniture", "revenue": 36733.0},
        {"category": "Office Supplies", "revenue": 3892.5},
    ]
    pie_spec = ChartSpec(
        chart_type="pie",
        x_column="category",
        y_columns=["revenue"],
        title="Revenue Share",
        insight_summary="Electronics accounts for the majority of revenue.",
    )
    fig_pie, _ = build_plotly_figure(pie_spec, ["category", "revenue"], pie_rows)
    assert fig_pie["data"][0]["type"] == "pie"
    assert fig_pie["data"][0]["labels"] == ["Electronics", "Furniture", "Office Supplies"]
    assert fig_pie["data"][0]["values"] == [101267.5, 36733.0, 3892.5]

    hist_rows = [{"order_amount": v} for v in [50, 120, 140, 300, 450]]
    hist_spec = ChartSpec(
        chart_type="histogram",
        x_column="order_amount",
        title="Order Amount Distribution",
        insight_summary="Most orders fall under 300.",
    )
    fig_hist, _ = build_plotly_figure(hist_spec, ["order_amount"], hist_rows)
    assert fig_hist["data"][0]["type"] == "histogram"
    assert fig_hist["data"][0]["x"] == [50, 120, 140, 300, 450]

    heat_rows = [
        {"region": "North", "quarter": "Q1", "net_revenue": 100.0},
        {"region": "North", "quarter": "Q2", "net_revenue": 150.0},
        {"region": "South", "quarter": "Q1", "net_revenue": 200.0},
        {"region": "South", "quarter": "Q2", "net_revenue": 250.0},
    ]
    heat_spec = ChartSpec(
        chart_type="heatmap",
        x_column="quarter",
        y_columns=["net_revenue"],
        color_column="region",
        title="Revenue Heatmap",
        insight_summary="South Q2 is highest.",
    )
    fig_heat, resolved_heat = build_plotly_figure(
        heat_spec, ["region", "quarter", "net_revenue"], heat_rows
    )
    assert resolved_heat.chart_type == "heatmap"
    assert fig_heat["data"][0]["type"] == "heatmap"
    assert len(fig_heat["data"][0]["z"]) == 2


def test_single_scalar_auto_kpi_and_table_and_empty_fallbacks() -> None:
    # 1. Single scalar forces KPI indicator even if spec asked for bar
    scalar_spec = ChartSpec(
        chart_type="bar",
        x_column=None,
        y_columns=["total_revenue"],
        title="Total Revenue",
        insight_summary="Total revenue is 141,893.00.",
    )
    fig_kpi, resolved_kpi = build_plotly_figure(
        scalar_spec, ["total_revenue"], [{"total_revenue": 141893.0}]
    )
    assert resolved_kpi.chart_type == "kpi"
    assert fig_kpi["data"][0]["type"] == "indicator"
    assert fig_kpi["data"][0]["value"] == 141893.0

    # 2. Invalid column falls back gracefully to table
    bad_spec = ChartSpec(
        chart_type="bar",
        x_column="hallucinated_column",
        y_columns=["total_revenue"],
        title="Broken Axis Mapping",
        insight_summary="Fallback test.",
    )
    rows = [{"category": "Electronics", "total_revenue": 101267.5}]
    fig_fb, resolved_fb = build_plotly_figure(bad_spec, ["category", "total_revenue"], rows)
    assert resolved_fb.chart_type == "table"
    assert fig_fb["data"][0]["type"] == "table"
    assert fig_fb["data"][0]["header"]["values"] == ["category", "total_revenue"]

    # 3. Empty query result renders safe empty table
    fig_empty, resolved_empty = build_plotly_figure(
        scalar_spec, ["category", "total_revenue"], []
    )
    assert resolved_empty.chart_type == "table"
    assert fig_empty["data"][0]["type"] == "table"
    assert fig_empty["data"][0]["cells"]["values"] == [[], []]


def test_graph_binds_full_results_while_sending_only_5_row_preview_to_llm() -> None:
    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_sqlite(conn, ECOMMERCE_SQLITE)
        profile = profile_database(conn, ingestion)

        fake_llm = ScriptedFakeLLM(
            router_decisions=[
                RouterDecision(intent="analytics", relevant_tables=["products"])
            ],
            sql_outputs=[
                SQLGenerationOutput(
                    sql_query=(
                        "SELECT product_name, unit_price FROM products "
                        "ORDER BY unit_price DESC"
                    ),
                    sql_reasoning="List all 15 products ordered by unit price descending.",
                )
            ],
            chart_specs=[
                ChartSpec(
                    chart_type="bar",
                    x_column="product_name",
                    y_columns=["unit_price"],
                    title="Product Unit Prices",
                    x_label="Product",
                    y_label="Unit Price ($)",
                    insight_summary="Quantum Laptop 14 is the highest priced product at $1,150.",
                )
            ],
        )

        graph = compile_agent_graph(include_viz=True)
        init_state = create_initial_state(
            session_id="test-viz-binding",
            user_prompt="Compare unit prices across all products",
            database_profile=profile.to_prompt_context(),
        )
        final_state = graph.invoke(
            init_state,
            config={
                "configurable": {
                    "llm": fake_llm,
                    "db_conn": conn,
                    "database_profile": profile,
                }
            },
        )

        # Verify LLM only saw 5 preview rows, while Plotly figure bound all 15 database rows!
        assert len(fake_llm.viz_prompts) == 1
        preview_section = fake_llm.viz_prompts[0].split("## First 5 Rows Preview\n")[1]
        preview_data = json.loads(preview_section)
        assert len(preview_data) == 5

        fig = final_state["plotly_figure"]
        assert fig is not None
        assert fig["data"][0]["type"] == "bar"
        assert len(fig["data"][0]["x"]) == 15
        assert len(fig["data"][0]["y"]) == 15
        assert fig["data"][0]["y"][0] == 1150.0
    finally:
        conn.close()
