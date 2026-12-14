"""Phase 1 tests for unified data ingestion and schema profiling."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from app.data.ingestor import (
    deduplicate_names,
    ingest_csv,
    ingest_excel,
    ingest_file,
    ingest_sqlite,
    sanitize_identifier,
)
from app.data.profiler import profile_database
from app.data.schemas import DatabaseProfile

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
MESSY_XLSX = SAMPLE_DIR / "messy_sales.xlsx"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"


def test_identifier_sanitization_and_deduplication() -> None:
    assert sanitize_identifier("Gross Revenue (₹)") == "gross_revenue"
    assert sanitize_identifier("Discount %") == "discount_pct"
    assert sanitize_identifier("2025 Q1 Sales") == "c_2025_q1_sales"
    assert sanitize_identifier("   ") == "col"

    assert deduplicate_names(["amount", "amount", "amount"]) == [
        "amount",
        "amount_2",
        "amount_3",
    ]
    assert deduplicate_names(["amount", "amount", "amount_2"]) == [
        "amount",
        "amount_2",
        "amount_2_2",
    ]


def test_messy_excel_ingestion_and_types() -> None:
    assert MESSY_XLSX.exists(), f"Missing sample workbook: {MESSY_XLSX}"

    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_excel(conn, MESSY_XLSX)
        assert set(ingestion.table_sources.keys()) == {
            "sales_transactions",
            "regional_targets",
        }

        profile = profile_database(conn, ingestion)
        assert profile.source_type == "excel"
        assert len(profile.tables) == 2

        sales_tbl = next(t for t in profile.tables if t.name == "sales_transactions")
        assert sales_tbl.row_count == 48
        col_types = {c.name: c.data_type for c in sales_tbl.columns}

        expected_cols = [
            "order_id",
            "order_date",
            "region",
            "category",
            "product_name",
            "units_sold",
            "gross_revenue",
            "discount_pct",
            "net_revenue",
        ]
        assert list(col_types.keys()) == expected_cols

        # Numeric and date columns must not degrade to VARCHAR.
        assert "INT" in col_types["units_sold"].upper()
        assert col_types["gross_revenue"].upper() in {"DOUBLE", "BIGINT"}
        assert col_types["discount_pct"].upper() in {"DOUBLE", "BIGINT"}
        assert col_types["net_revenue"].upper() in {"DOUBLE", "BIGINT"}
        assert col_types["order_date"].upper() == "DATE"
        assert col_types["region"].upper() == "VARCHAR"

        # Verify numeric aggregation works directly in DuckDB.
        total_net, total_units = conn.execute(
            "SELECT SUM(net_revenue), SUM(units_sold) FROM sales_transactions"
        ).fetchone()
        assert total_net > 0
        assert total_units > 0

        targets_tbl = next(t for t in profile.tables if t.name == "regional_targets")
        assert targets_tbl.row_count == 16
        target_types = {c.name: c.data_type for c in targets_tbl.columns}
        assert target_types["target_revenue"].upper() in {"DOUBLE", "BIGINT"}
        assert target_types["target_attainment_pct"].upper() == "DOUBLE"

        # Verify prompt context output is compact and informative.
        ctx = profile.to_prompt_context()
        assert "TABLE sales_transactions" in ctx
        assert "TABLE regional_targets" in ctx
        assert "net_revenue" in ctx
        assert "top_values=" in ctx
    finally:
        conn.close()


def test_csv_ingestion_currency_and_null_profiling(tmp_path: Path) -> None:
    csv_path = tmp_path / "2025 Monthly Spend.csv"
    csv_path.write_text(
        "Item Name,Spend ($),Share %,Notes\n"
        'Cloud Hosting,"$1,250.50",42.5%,Primary\n'
        'Analytics Tool,"(300.00)",10.0%,Credit\n'
        "Office WiFi,₹12500,47.5%,N/A\n"
        "Misc,NULL,0%,\n",
        encoding="utf-8",
    )

    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_csv(conn, csv_path)
        assert "t_2025_monthly_spend" in ingestion.table_sources

        profile = profile_database(conn, ingestion)
        tbl = profile.tables[0]
        assert tbl.row_count == 4

        col_map = {c.name: c for c in tbl.columns}
        assert col_map["spend"].data_type.upper() == "DOUBLE"
        assert col_map["spend"].null_count == 1
        assert col_map["spend"].null_pct == 25.0
        assert col_map["spend"].min_value == -300.0
        assert col_map["spend"].max_value == 12500.0
        assert col_map["share_pct"].data_type.upper() == "DOUBLE"
        assert col_map["notes"].null_count == 2
        assert col_map["notes"].null_pct == 50.0
    finally:
        conn.close()


def test_sqlite_ingestion_and_multitable_join() -> None:
    assert ECOMMERCE_SQLITE.exists(), f"Missing sample SQLite DB: {ECOMMERCE_SQLITE}"

    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_sqlite(conn, ECOMMERCE_SQLITE)
        assert set(ingestion.table_sources.keys()) == {"customers", "orders", "products"}

        profile = profile_database(conn, ingestion)
        assert profile.source_type == "sqlite"

        counts = {t.name: t.row_count for t in profile.tables}
        assert counts == {"customers": 50, "orders": 200, "products": 15}

        # Verify cross-table join works through the unified DuckDB interface.
        rows = conn.execute(
            """
            SELECT p.category, ROUND(SUM(o.total_amount), 2) AS revenue
            FROM orders o
            JOIN products p ON o.product_id = p.product_id
            JOIN customers c ON o.customer_id = c.customer_id
            GROUP BY p.category
            ORDER BY revenue DESC
            """
        ).fetchall()
        assert len(rows) == 3
        assert all(row[1] > 0 for row in rows)

        # Verify prompt context & table pruning + Pydantic v2 serialization round-trip.
        pruned_ctx = profile.to_prompt_context(selected_tables=["orders", "products"])
        assert "TABLE orders" in pruned_ctx
        assert "TABLE products" in pruned_ctx
        assert "TABLE customers" not in pruned_ctx

        dumped = profile.model_dump()
        restored = DatabaseProfile.model_validate(dumped)
        assert restored == profile
    finally:
        conn.close()


def test_ingest_file_errors(tmp_path: Path) -> None:
    conn = duckdb.connect(":memory:")
    try:
        bad_file = tmp_path / "notes.txt"
        bad_file.write_text("hello", encoding="utf-8")
        with pytest.raises(ValueError, match="Unsupported file type"):
            ingest_file(conn, bad_file)

        with pytest.raises(FileNotFoundError):
            ingest_sqlite(conn, tmp_path / "nonexistent.sqlite")
    finally:
        conn.close()
