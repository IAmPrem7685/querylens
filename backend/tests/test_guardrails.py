"""Phase 2 unit tests for AST-level SQL guardrails."""

from __future__ import annotations

import pytest

from app.agent.guardrails import validate_and_sanitize_sql


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders WHERE order_id = 1",
        "UPDATE orders SET total_amount = 0",
        "INSERT INTO customers VALUES (999, 'X', 'x@x.com', 'NYC', 'US', 'Consumer', '2025-01-01')",
        "ALTER TABLE orders ADD COLUMN evil TEXT",
        "ATTACH '/tmp/evil.sqlite' AS evil",
        "DETACH ext_sqlite",
        "COPY orders TO '/tmp/leak.csv'",
        "CREATE TABLE hacked AS SELECT * FROM orders",
        "TRUNCATE TABLE orders",
        "PRAGMA database_list",
        "SELECT 1; DROP TABLE orders;",
        "SELECT * FROM orders; SELECT * FROM customers;",
        "SELECT * INTO backup_orders FROM orders",
        "SELECT * FROM read_csv_auto('/etc/passwd')",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_parquet('/tmp/secret.parquet')",
        "SELECT * FROM read_json('/tmp/secret.json')",
        "SELECT * FROM glob('/*')",
        "SELECT * FROM duckdb_secrets()",
        "WITH stolen AS (SELECT * FROM read_csv_auto('/etc/passwd')) SELECT * FROM stolen",
        "",
        "   -- just a comment",
        "SELEC * FORM orders",
    ],
)
def test_destructive_and_unsafe_sql_blocked(sql: str) -> None:
    result = validate_and_sanitize_sql(sql, default_limit=5000)
    assert result.is_valid is False
    assert result.safe_sql is None
    assert result.error


def test_auto_inject_limit_and_preserve_smaller_limit() -> None:
    res_no_limit = validate_and_sanitize_sql(
        "SELECT region, SUM(net_revenue) AS revenue FROM sales_transactions GROUP BY region",
        default_limit=5000,
    )
    assert res_no_limit.is_valid is True
    assert res_no_limit.safe_sql is not None
    assert "LIMIT 5000" in res_no_limit.safe_sql.upper()

    res_small_limit = validate_and_sanitize_sql(
        "SELECT * FROM orders ORDER BY total_amount DESC LIMIT 15",
        default_limit=5000,
    )
    assert res_small_limit.is_valid is True
    assert res_small_limit.safe_sql is not None
    assert "LIMIT 15" in res_small_limit.safe_sql.upper()
    assert "LIMIT 5000" not in res_small_limit.safe_sql.upper()


def test_clamp_excessive_limit_and_allow_cte_and_union() -> None:
    res_excessive = validate_and_sanitize_sql(
        "SELECT * FROM orders LIMIT 99999",
        default_limit=5000,
    )
    assert res_excessive.is_valid is True
    assert res_excessive.safe_sql is not None
    assert "LIMIT 5000" in res_excessive.safe_sql.upper()

    res_cte = validate_and_sanitize_sql(
        "WITH top_orders AS (SELECT customer_id, total_amount FROM orders) "
        "SELECT customer_id, SUM(total_amount) AS spend FROM top_orders GROUP BY customer_id",
        default_limit=5000,
    )
    assert res_cte.is_valid is True
    assert res_cte.safe_sql is not None
    assert "LIMIT 5000" in res_cte.safe_sql.upper()

    res_union = validate_and_sanitize_sql(
        "SELECT region FROM sales_transactions UNION ALL SELECT region FROM regional_targets",
        default_limit=5000,
    )
    assert res_union.is_valid is True
    assert res_union.safe_sql is not None
    assert "LIMIT 5000" in res_union.safe_sql.upper()


def test_strips_markdown_fences() -> None:
    res = validate_and_sanitize_sql("```sql\nSELECT COUNT(*) AS cnt FROM orders\n```")
    assert res.is_valid is True
    assert res.safe_sql is not None
    assert "SELECT COUNT(*)" in res.safe_sql.upper()
