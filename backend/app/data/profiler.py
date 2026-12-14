"""Schema and statistical profiler for DuckDB tables."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

import duckdb

from app.data.ingestor import IngestionResult
from app.data.schemas import ColumnProfile, DatabaseProfile, TableProfile

_NUMERIC_TYPE_PREFIXES = (
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "INT",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "FLOAT",
    "DOUBLE",
    "REAL",
    "DECIMAL",
    "NUMERIC",
)
_TEMPORAL_TYPE_PREFIXES = ("DATE", "TIMESTAMP", "TIME")


def _is_range_type(duckdb_type: str) -> bool:
    upper = duckdb_type.upper()
    return upper.startswith(_NUMERIC_TYPE_PREFIXES) or upper.startswith(_TEMPORAL_TYPE_PREFIXES)


def _to_json_scalar(value: Any) -> str | int | float | bool | None:
    if value is None:
        return None
    if isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def profile_table(
    conn: duckdb.DuckDBPyConnection,
    table_name: str,
    source_name: str | None = None,
    original_columns: dict[str, str] | None = None,
) -> TableProfile:
    """Compute row count, column types, null %, distinct count, min/max, and top 5 values."""
    escaped_table = table_name.replace('"', '""')
    row_count = int(conn.execute(f'SELECT COUNT(*) FROM "{escaped_table}"').fetchone()[0])

    describe_rows = conn.execute(f'DESCRIBE "{escaped_table}"').fetchall()
    # DESCRIBE returns: (column_name, column_type, null, key, default, extra)
    columns: list[ColumnProfile] = []

    for col_info in describe_rows:
        col_name = str(col_info[0])
        col_type = str(col_info[1])
        nullable = str(col_info[2]).upper() == "YES"
        escaped_col = col_name.replace('"', '""')

        if row_count == 0:
            columns.append(
                ColumnProfile(
                    name=col_name,
                    original_name=(original_columns or {}).get(col_name),
                    data_type=col_type,
                    nullable=nullable,
                )
            )
            continue

        if _is_range_type(col_type):
            stats_sql = (
                f'SELECT COUNT(*) - COUNT("{escaped_col}") AS null_cnt, '
                f'COUNT(DISTINCT "{escaped_col}") AS distinct_cnt, '
                f'MIN("{escaped_col}") AS min_val, '
                f'MAX("{escaped_col}") AS max_val '
                f'FROM "{escaped_table}"'
            )
            null_cnt, distinct_cnt, min_val, max_val = conn.execute(stats_sql).fetchone()
        else:
            stats_sql = (
                f'SELECT COUNT(*) - COUNT("{escaped_col}") AS null_cnt, '
                f'COUNT(DISTINCT "{escaped_col}") AS distinct_cnt '
                f'FROM "{escaped_table}"'
            )
            null_cnt, distinct_cnt = conn.execute(stats_sql).fetchone()
            min_val, max_val = None, None

        top_rows = conn.execute(
            f'SELECT "{escaped_col}", COUNT(*) AS freq '
            f'FROM "{escaped_table}" '
            f'WHERE "{escaped_col}" IS NOT NULL '
            f'GROUP BY "{escaped_col}" '
            f'ORDER BY freq DESC, "{escaped_col}" ASC '
            f'LIMIT 5'
        ).fetchall()

        sample_values = [_to_json_scalar(row[0]) for row in top_rows]
        null_cnt_int = int(null_cnt)
        null_pct = round((null_cnt_int / row_count) * 100.0, 2) if row_count > 0 else 0.0

        min_scalar = _to_json_scalar(min_val)
        max_scalar = _to_json_scalar(max_val)

        columns.append(
            ColumnProfile(
                name=col_name,
                original_name=(original_columns or {}).get(col_name),
                data_type=col_type,
                nullable=nullable,
                null_count=null_cnt_int,
                null_pct=null_pct,
                distinct_count=int(distinct_cnt),
                min_value=min_scalar if isinstance(min_scalar, (str, int, float)) else None,
                max_value=max_scalar if isinstance(max_scalar, (str, int, float)) else None,
                sample_values=sample_values,
            )
        )

    return TableProfile(
        name=table_name,
        source_name=source_name,
        row_count=row_count,
        columns=columns,
    )


def profile_database(
    conn: duckdb.DuckDBPyConnection,
    ingestion: IngestionResult,
) -> DatabaseProfile:
    """Profile all tables registered from an IngestionResult."""
    source_type: Literal["excel", "csv", "sqlite", "postgres", "mixed"]
    if ingestion.source_type in {"excel", "csv", "sqlite", "postgres"}:
        source_type = ingestion.source_type  # type: ignore[assignment]
    else:
        source_type = "mixed"

    table_profiles = [
        profile_table(
            conn=conn,
            table_name=table_name,
            source_name=source_name,
            original_columns=ingestion.original_columns.get(table_name),
        )
        for table_name, source_name in ingestion.table_sources.items()
    ]

    return DatabaseProfile(
        source_type=source_type,
        source_label=ingestion.source_label,
        tables=table_profiles,
    )
