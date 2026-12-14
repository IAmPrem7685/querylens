"""Sprint 1 unit tests for deterministic DuckDB variance driver attribution."""

from __future__ import annotations

from pathlib import Path

import duckdb

from app.dashboard.driver_analysis import compute_variance_drivers, explain_spike
from app.dashboard.schemas import ActiveFilter
from app.data.ingestor import ingest_excel, ingest_sqlite
from app.data.profiler import profile_database
from app.data.session_store import SessionData

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"
MESSY_XLSX = SAMPLE_DIR / "messy_sales.xlsx"


def test_driver_analysis_on_messy_sales_excel() -> None:
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_excel(conn, MESSY_XLSX))
        sess = SessionData(session_id="drv-excel", conn=conn, profile=profile)

        base_sql = (
            "SELECT region, ROUND(SUM(net_revenue), 2) AS total_net_revenue "
            "FROM sales_transactions GROUP BY region ORDER BY total_net_revenue DESC"
        )
        explanation = explain_spike(
            session=sess,
            base_sql=base_sql,
            active_filters=[],
            target_table="sales_transactions",
            date_or_x_col="region",
            selected_x="East",
            metric_col="total_net_revenue",
            llm=None,
        )

        # Verify exact match with East total net revenue in DuckDB
        expected_east = conn.execute(
            "SELECT ROUND(SUM(net_revenue), 2) FROM sales_transactions WHERE region = 'East'"
        ).fetchone()[0]
        assert round(explanation.selected_metric_value, 2) == expected_east
        assert len(explanation.drivers) == 3
        assert abs(explanation.drivers[0].delta) >= abs(explanation.drivers[1].delta)
        assert "East" in explanation.narrative
    finally:
        conn.close()


def test_driver_analysis_with_joined_tables_and_active_filter() -> None:
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_sqlite(conn, ECOMMERCE_SQLITE))
        sess = SessionData(session_id="drv-sqlite", conn=conn, profile=profile)

        base_sql = (
            "SELECT STRFTIME(CAST(o.order_date AS DATE), '%Y-%m') AS order_month, "
            "ROUND(SUM(o.total_amount), 2) AS monthly_revenue "
            "FROM orders o JOIN products p ON o.product_id = p.product_id "
            "GROUP BY order_month ORDER BY order_month"
        )
        # Pick the highest revenue month dynamically
        top_month, top_val = conn.execute(
            "SELECT STRFTIME(CAST(order_date AS DATE), '%Y-%m') AS m, ROUND(SUM(total_amount), 2) AS rev "
            "FROM orders WHERE order_status = 'Delivered' GROUP BY m ORDER BY rev DESC LIMIT 1"
        ).fetchone()

        sel_v, base_v, delta, pct, drivers = compute_variance_drivers(
            session=sess,
            base_sql=base_sql,
            active_filters=[
                ActiveFilter(
                    table="orders",
                    column="order_status",
                    filter_type="categorical",
                    values=["Delivered"],
                )
            ],
            target_table="orders",
            date_or_x_col="order_month",
            selected_x=top_month,
            metric_col="monthly_revenue",
            top_k=3,
        )

        assert round(sel_v, 2) == top_val
        assert delta == round(sel_v - base_v, 4)
        assert pct is not None
        assert len(drivers) == 3
        assert all(d.dimension != "order_month" for d in drivers)
    finally:
        conn.close()
