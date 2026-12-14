"""Sprint 1 unit tests for Zero-LLM filter inference and SQLGlot AST subquery rewriting."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from app.dashboard.filter_engine import (
    apply_filters_to_sql,
    extract_bound_tables,
    infer_global_filters,
    refresh_dashboard_widgets,
)
from app.dashboard.schemas import ActiveFilter, DashboardManifest, DashboardWidget
from app.data.ingestor import ingest_excel, ingest_sqlite
from app.data.profiler import profile_database
from app.data.session_store import SessionData

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"
MESSY_XLSX = SAMPLE_DIR / "messy_sales.xlsx"


def test_infer_global_filters_and_extract_bound_tables() -> None:
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_sqlite(conn, ECOMMERCE_SQLITE))
        filters = infer_global_filters(profile, conn=conn, max_filters=4)
        assert len(filters) == 4
        assert filters[0].filter_type == "date_range"
        assert filters[0].column == "order_date"
        assert any(f.filter_type == "categorical" and len(f.options) >= 2 for f in filters)

        cte_sql = (
            "WITH top_orders AS (SELECT customer_id, total_amount FROM orders) "
            "SELECT c.country, SUM(t.total_amount) AS rev "
            "FROM top_orders t JOIN customers c ON t.customer_id = c.customer_id "
            "GROUP BY c.country"
        )
        assert set(extract_bound_tables(cte_sql)) == {"orders", "customers"}
    finally:
        conn.close()


def test_ast_subquery_rewriting_simple_join_cte_group_having_and_ranges() -> None:
    schema_cols = {
        "orders": {
            "order_id",
            "customer_id",
            "product_id",
            "order_date",
            "quantity",
            "discount_pct",
            "total_amount",
            "order_status",
            "payment_method",
        },
        "products": {"product_id", "product_name", "category", "unit_price", "cost_price"},
        "customers": {"customer_id", "full_name", "city", "country", "segment"},
    }

    # 1. Simple SELECT with categorical IN + numeric range
    base_simple = "SELECT order_status, SUM(total_amount) AS rev FROM orders GROUP BY order_status HAVING SUM(total_amount) > 100"
    rewritten_simple = apply_filters_to_sql(
        base_simple,
        [
            ActiveFilter(table="orders", column="order_status", filter_type="categorical", values=["Delivered", "Shipped"]),
            ActiveFilter(table="orders", column="total_amount", filter_type="numeric_range", min_val=50, max_val=2000),
        ],
        schema_cols,
    )
    assert "(SELECT * FROM orders WHERE" in rewritten_simple or '(SELECT * FROM "orders" WHERE' in rewritten_simple
    assert "HAVING" in rewritten_simple.upper()
    assert "LIMIT 5000" in rewritten_simple.upper()

    # 2. Multi-table JOIN + CTE preserving aliases + date_range
    base_cte_join = (
        "WITH cust_orders AS ("
        "  SELECT o.customer_id, o.product_id, o.total_amount "
        "  FROM orders o"
        ") "
        "SELECT c.country, p.category, ROUND(SUM(co.total_amount), 2) AS rev "
        "FROM cust_orders co "
        "JOIN customers c ON co.customer_id = c.customer_id "
        "JOIN products p ON co.product_id = p.product_id "
        "GROUP BY c.country, p.category"
    )
    rewritten_join = apply_filters_to_sql(
        base_cte_join,
        [
            ActiveFilter(table="orders", column="order_date", filter_type="date_range", min_val="2024-06-01", max_val="2025-03-31"),
            ActiveFilter(table="products", column="category", filter_type="categorical", values=["Electronics"]),
        ],
        schema_cols,
    )

    conn = duckdb.connect(":memory:")
    try:
        ingest_sqlite(conn, ECOMMERCE_SQLITE)
        rows = conn.execute(rewritten_join).fetchall()
        assert len(rows) > 0
        assert all(row[1] == "Electronics" for row in rows)
    finally:
        conn.close()


def test_filter_injection_and_invalid_column_security() -> None:
    schema_cols = {
        "orders": {"order_id", "order_date", "order_status", "total_amount"},
    }
    base_sql = "SELECT order_status, COUNT(*) AS cnt FROM orders GROUP BY order_status"

    # SQL injection attempt inside categorical value is safely literalized, not executable
    safe_escaped = apply_filters_to_sql(
        base_sql,
        [ActiveFilter(table="orders", column="order_status", filter_type="categorical", values=["Delivered' OR '1'='1"])],
        schema_cols,
    )
    conn = duckdb.connect(":memory:")
    try:
        ingest_sqlite(conn, ECOMMERCE_SQLITE)
        # Must match 0 rows (never bypass via OR '1'='1')
        assert conn.execute(safe_escaped).fetchall() == []
    finally:
        conn.close()

    # Injection inside date_range or numeric_range or unknown column raises ValueError
    with pytest.raises(ValueError, match="Invalid ISO date"):
        apply_filters_to_sql(
            base_sql,
            [ActiveFilter(table="orders", column="order_date", filter_type="date_range", min_val="2025-01-01; DROP TABLE orders")],
            schema_cols,
        )

    with pytest.raises(ValueError, match="Invalid numeric"):
        apply_filters_to_sql(
            base_sql,
            [ActiveFilter(table="orders", column="total_amount", filter_type="numeric_range", min_val="10 OR 1=1")],
            schema_cols,
        )

    with pytest.raises(ValueError, match="unknown column"):
        apply_filters_to_sql(
            base_sql,
            [ActiveFilter(table="orders", column="nonexistent_col", filter_type="categorical", values=["x"])],
            schema_cols,
        )


def test_refresh_dashboard_widgets_skips_untouched_tables_and_is_fast() -> None:
    conn = duckdb.connect(":memory:")
    try:
        profile = profile_database(conn, ingest_excel(conn, MESSY_XLSX))
        sess = SessionData(session_id="test-refresh", conn=conn, profile=profile)

        w_sales = DashboardWidget(
            id="w_sales",
            title="Net Revenue by Region",
            kind="chart",
            col_span=6,
            base_sql="SELECT region, ROUND(SUM(net_revenue), 2) AS rev FROM sales_transactions GROUP BY region LIMIT 5000",
            effective_sql="SELECT region, ROUND(SUM(net_revenue), 2) AS rev FROM sales_transactions GROUP BY region LIMIT 5000",
            bound_tables=["sales_transactions"],
            chart_spec={
                "chart_type": "bar",
                "x_column": "region",
                "y_columns": ["rev"],
                "title": "Net Revenue by Region",
                "insight_summary": "Regional net revenue.",
            },
        )
        w_targets = DashboardWidget(
            id="w_targets",
            title="Targets by Quarter",
            kind="chart",
            col_span=6,
            base_sql="SELECT quarter, SUM(target_revenue) AS target FROM regional_targets GROUP BY quarter LIMIT 5000",
            effective_sql="SELECT quarter, SUM(target_revenue) AS target FROM regional_targets GROUP BY quarter LIMIT 5000",
            bound_tables=["regional_targets"],
            chart_spec={
                "chart_type": "bar",
                "x_column": "quarter",
                "y_columns": ["target"],
                "title": "Targets by Quarter",
                "insight_summary": "Quarterly targets.",
            },
            result_rows=[{"quarter": "Q1", "target": 999}],
            row_count=1,
        )

        manifest = DashboardManifest(
            dashboard_id="dash-1",
            title="Sales",
            description="Test",
            widgets=[w_sales, w_targets],
        )

        # Apply filter only on sales_transactions -> w_targets must NOT be refreshed!
        flt = [ActiveFilter(table="sales_transactions", column="region", filter_type="categorical", values=["East"])]
        updated, refreshed_ids, elapsed_ms = refresh_dashboard_widgets(sess, manifest, flt)

        assert refreshed_ids == ["w_sales"]
        assert elapsed_ms < 50.0
        assert updated.widgets[0].row_count == 1
        assert updated.widgets[0].result_rows[0]["region"] == "East"
        # Untouched widget kept its sentinel row_count/data intact
        assert updated.widgets[1].result_rows == [{"quarter": "Q1", "target": 999}]

        # Clearing filters must refresh w_sales back to all 4 regions
        cleared, cleared_ids, _ = refresh_dashboard_widgets(sess, updated, [])
        assert cleared_ids == ["w_sales"]
        assert cleared.widgets[0].row_count == 4
    finally:
        conn.close()
