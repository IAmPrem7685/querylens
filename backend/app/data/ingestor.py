"""Unified data ingestion into DuckDB for Excel, CSV, SQLite, and PostgreSQL sources."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import duckdb
import openpyxl
import pandas as pd
from sqlalchemy import create_engine, inspect, text

_CURRENCY_PREFIX_RE = re.compile(r"^(?:INR|USD|EUR|GBP|JPY)\s+", re.IGNORECASE)
_CURRENCY_SYMBOLS = ("₹", "$", "€", "£", "¥")
_PURE_NUMERIC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_DATE_HINT_RE = re.compile(r"(?:\d{1,4}[-/]\d{1,2}[-/]\d{1,4}|\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{2,4})")
_NULL_TOKENS = {"", "null", "none", "na", "n/a", "nan", "-"}
_EXPLICIT_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%m-%d-%Y",
    "%Y-%m-%d %H:%M:%S",
)


@dataclass
class IngestionResult:
    """Summary of tables registered in DuckDB by an ingestion operation."""

    source_type: str
    source_label: str
    table_sources: dict[str, str] = field(default_factory=dict)
    original_columns: dict[str, dict[str, str]] = field(default_factory=dict)


def sanitize_identifier(raw: Any, fallback: str = "col", prefix_digit: str = "c_") -> str:
    """Convert an arbitrary header or sheet name into a valid snake_case SQL identifier."""
    text_val = "" if raw is None else str(raw).strip()
    if not text_val:
        return fallback

    # Preserve semantic meaning of % while stripping currency symbols.
    text_val = text_val.replace("%", " pct ")
    for sym in _CURRENCY_SYMBOLS:
        text_val = text_val.replace(sym, "")

    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text_val.lower()).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        return fallback
    if cleaned[0].isdigit():
        cleaned = f"{prefix_digit}{cleaned}"
    return cleaned


def deduplicate_names(names: list[str]) -> list[str]:
    """Ensure all identifiers in a list are unique by appending _2, _3, ... on collisions."""
    seen: dict[str, int] = {}
    unique: list[str] = []
    for name in names:
        if name not in seen:
            seen[name] = 1
            unique.append(name)
        else:
            seen[name] += 1
            candidate = f"{name}_{seen[name]}"
            while candidate in seen:
                seen[name] += 1
                candidate = f"{name}_{seen[name]}"
            seen[candidate] = 1
            unique.append(candidate)
    return unique


def _is_empty_cell(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str) and not val.strip():
        return True
    return False


def _detect_header_row(rows: list[list[Any]], scan_limit: int = 20) -> int:
    """Heuristically identify the true header row index in a messy worksheet."""
    if not rows:
        return 0

    non_empty_counts = [sum(1 for cell in row if not _is_empty_cell(cell)) for row in rows[:50]]
    max_width = max(non_empty_counts, default=0)
    if max_width == 0:
        return 0

    best_idx = 0
    best_score = float("-inf")
    limit = min(len(rows), scan_limit)

    for idx in range(limit):
        row = rows[idx]
        values = [cell for cell in row if not _is_empty_cell(cell)]
        non_empty = len(values)
        if non_empty == 0:
            continue
        if max_width >= 2 and non_empty < 2:
            # Single-cell title banners should never win over multi-column headers.
            continue

        str_cells = [v.strip() for v in values if isinstance(v, str)]
        str_ratio = len(str_cells) / non_empty
        unique_ratio = len({str(v).strip().lower() for v in values}) / non_empty
        width_ratio = non_empty / max_width
        avg_len = sum(len(s) for s in str_cells) / max(len(str_cells), 1)
        length_penalty = 0.0 if avg_len <= 35 else min((avg_len - 35) * 0.08, 3.0)

        # Check whether the following non-empty row looks like data rather than another banner.
        next_data_bonus = 0.0
        for next_row in rows[idx + 1 : idx + 4]:
            next_vals = [c for c in next_row if not _is_empty_cell(c)]
            if not next_vals:
                continue
            if len(next_vals) >= max(2, int(non_empty * 0.6)):
                has_non_header_value = any(
                    isinstance(v, (int, float))
                    or (isinstance(v, str) and (any(ch.isdigit() for ch in v)))
                    for v in next_vals
                )
                next_data_bonus = 2.0 if has_non_header_value else 0.5
            break

        score = (
            width_ratio * 4.0
            + str_ratio * 3.0
            + unique_ratio * 2.0
            + next_data_bonus
            - length_penalty
            - idx * 0.05
        )
        if score > best_score:
            best_score = score
            best_idx = idx

    return best_idx


def _parse_numeric_string(raw: str) -> tuple[float, bool] | None:
    """Parse a currency, comma-formatted, or percentage string into (value, is_float_hint)."""
    s = raw.strip()
    if s.lower() in _NULL_TOKENS:
        return None

    negative = False
    if s.startswith("(") and s.endswith(")") and len(s) > 2:
        negative = True
        s = s[1:-1].strip()

    s = _CURRENCY_PREFIX_RE.sub("", s).strip()
    for sym in _CURRENCY_SYMBOLS:
        s = s.replace(sym, "")
    s = s.strip()

    is_pct = False
    if s.endswith("%"):
        is_pct = True
        s = s[:-1].strip()

    s = s.replace(",", "").replace(" ", "")
    if not _PURE_NUMERIC_RE.match(s):
        return None

    val = float(s)
    if negative:
        val = -val
    is_float_hint = is_pct or ("." in s)
    return val, is_float_hint


def _try_parse_numeric_series(series: pd.Series) -> pd.Series | None:
    """Convert a string/object Series of currency, comma, or percentage strings to numeric."""
    non_null = [v for v in series.tolist() if pd.notna(v) and str(v).strip().lower() not in _NULL_TOKENS]
    if not non_null:
        return None

    parsed_map: dict[int, float | None] = {}
    matched = 0
    has_float_hint = False

    for idx, val in series.items():
        if pd.isna(val) or str(val).strip().lower() in _NULL_TOKENS:
            parsed_map[idx] = None
            continue
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            parsed_map[idx] = float(val)
            matched += 1
            if isinstance(val, float) and not float(val).is_integer():
                has_float_hint = True
            continue
        parsed = _parse_numeric_string(str(val))
        if parsed is None:
            parsed_map[idx] = None
            continue
        num_val, float_hint = parsed
        parsed_map[idx] = num_val
        matched += 1
        has_float_hint = has_float_hint or float_hint

    if matched / len(non_null) < 0.8:
        return None

    values = [parsed_map[idx] for idx in series.index]
    if not has_float_hint and all(v is None or float(v).is_integer() for v in values):
        return pd.Series([int(v) if v is not None else pd.NA for v in values], index=series.index, dtype="Int64")
    return pd.Series(values, index=series.index, dtype="float64")


def _try_parse_date_series(series: pd.Series) -> tuple[pd.Series, bool] | None:
    """Convert a string/object Series of date strings to datetime64 if >=80% match.

    Returns (parsed_series, is_date_only) or None.
    """
    non_null = [str(v).strip() for v in series.tolist() if pd.notna(v) and str(v).strip().lower() not in _NULL_TOKENS]
    if not non_null:
        return None

    # Require most values to look like dates so IDs or categories aren't misparsed.
    date_like = sum(1 for s in non_null if len(s) >= 6 and _DATE_HINT_RE.search(s))
    if date_like / len(non_null) < 0.8:
        return None

    cleaned = series.apply(
        lambda v: None if pd.isna(v) or str(v).strip().lower() in _NULL_TOKENS else str(v).strip()
    )

    parsed_values: list[pd.Timestamp | None] = []
    matched = 0
    for val in cleaned.tolist():
        if val is None:
            parsed_values.append(None)
            continue
        ts = None
        for fmt in _EXPLICIT_DATE_FORMATS:
            try:
                ts = pd.to_datetime(val, format=fmt)
                break
            except (ValueError, TypeError):
                continue
        if ts is None:
            try:
                ts = pd.to_datetime(val, format="mixed")
            except (ValueError, TypeError):
                ts = pd.NaT
        if pd.notna(ts):
            parsed_values.append(ts)
            matched += 1
        else:
            parsed_values.append(None)

    if matched / len(non_null) < 0.8:
        return None

    dt_series = pd.to_datetime(pd.Series(parsed_values, index=series.index))
    non_na_dt = dt_series.dropna()
    is_date_only = bool(
        len(non_na_dt) > 0
        and (non_na_dt.dt.hour == 0).all()
        and (non_na_dt.dt.minute == 0).all()
        and (non_na_dt.dt.second == 0).all()
    )
    return dt_series, is_date_only


def _clean_dataframe(df: pd.DataFrame) -> tuple[pd.DataFrame, set[str], dict[str, str]]:
    """Sanitize column names, drop empty rows/columns, and coerce numeric/date types.

    Returns (cleaned_df, date_only_columns, original_col_mapping).
    """
    df = df.dropna(how="all").copy()

    # Drop completely empty columns that have empty/unnamed headers.
    keep_cols = []
    for col in df.columns:
        col_str = "" if col is None else str(col).strip()
        is_unnamed = not col_str or col_str.lower().startswith("unnamed:")
        if is_unnamed and df[col].isna().all():
            continue
        keep_cols.append(col)
    df = df[keep_cols]

    raw_names = [str(c).strip() if c is not None else "" for c in df.columns]
    sanitized = deduplicate_names([sanitize_identifier(name, fallback="col") for name in raw_names])
    original_mapping = dict(zip(sanitized, raw_names))
    df.columns = sanitized

    date_only_cols: set[str] = set()
    for col in df.columns:
        ser = df[col]
        if pd.api.types.is_bool_dtype(ser):
            continue
        if pd.api.types.is_numeric_dtype(ser):
            if pd.api.types.is_float_dtype(ser):
                non_na = ser.dropna()
                if len(non_na) > 0 and (non_na % 1 == 0).all():
                    df[col] = ser.astype("Int64")
            continue
        if pd.api.types.is_datetime64_any_dtype(ser):
            non_na = ser.dropna()
            if (
                len(non_na) > 0
                and (non_na.dt.hour == 0).all()
                and (non_na.dt.minute == 0).all()
                and (non_na.dt.second == 0).all()
            ):
                date_only_cols.add(col)
            continue

        numeric_converted = _try_parse_numeric_series(ser)
        if numeric_converted is not None:
            df[col] = numeric_converted
            continue

        date_result = _try_parse_date_series(ser)
        if date_result is not None:
            dt_series, is_date_only = date_result
            df[col] = dt_series
            if is_date_only:
                date_only_cols.add(col)
            continue

        # Normalize string column blanks to None.
        df[col] = ser.apply(
            lambda v: None if pd.isna(v) or str(v).strip().lower() in _NULL_TOKENS else str(v).strip()
        )

    return df.reset_index(drop=True), date_only_cols, original_mapping


def _register_dataframe_in_duckdb(
    conn: duckdb.DuckDBPyConnection,
    table_name: str,
    df: pd.DataFrame,
    date_only_cols: set[str],
) -> None:
    """Register a cleaned DataFrame as a native DuckDB table with proper DATE casts."""
    temp_name = f"__tmp_{table_name}"
    conn.register(temp_name, df)
    try:
        select_exprs = [
            f'CAST("{col}" AS DATE) AS "{col}"' if col in date_only_cols else f'"{col}"'
            for col in df.columns
        ]
        select_sql = ", ".join(select_exprs) if select_exprs else "*"
        conn.execute(f'CREATE OR REPLACE TABLE "{table_name}" AS SELECT {select_sql} FROM "{temp_name}"')
    finally:
        conn.unregister(temp_name)


def ingest_excel(conn: duckdb.DuckDBPyConnection, file_path: Path) -> IngestionResult:
    """Ingest all non-empty worksheets from an Excel workbook into DuckDB."""
    wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
    result = IngestionResult(source_type="excel", source_label=file_path.name)

    used_table_names: list[str] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows = [list(row) for row in ws.iter_rows(values_only=True)]
            # Trim completely empty rows before checking if sheet has data.
            if not any(any(not _is_empty_cell(c) for c in r) for r in rows):
                continue

            header_idx = _detect_header_row(rows)
            raw_headers = rows[header_idx]
            data_rows = rows[header_idx + 1 :]

            # Trim trailing empty columns beyond the header/data width.
            max_cols = max(
                [len(raw_headers)] + [len(r) for r in data_rows],
                default=0,
            )
            padded_headers = list(raw_headers) + [None] * (max_cols - len(raw_headers))
            padded_rows = [list(r) + [None] * (max_cols - len(r)) for r in data_rows]

            df = pd.DataFrame(padded_rows, columns=padded_headers)
            cleaned_df, date_only_cols, orig_cols = _clean_dataframe(df)
            if cleaned_df.empty and len(cleaned_df.columns) == 0:
                continue

            base_table = sanitize_identifier(sheet_name, fallback="sheet", prefix_digit="t_")
            table_name = deduplicate_names(used_table_names + [base_table])[-1]
            used_table_names.append(table_name)

            _register_dataframe_in_duckdb(conn, table_name, cleaned_df, date_only_cols)
            result.table_sources[table_name] = sheet_name
            result.original_columns[table_name] = orig_cols
    finally:
        wb.close()

    if not result.table_sources:
        raise ValueError(f"No readable tabular sheets found in workbook '{file_path.name}'.")

    return result


def ingest_csv(conn: duckdb.DuckDBPyConnection, file_path: Path) -> IngestionResult:
    """Ingest a CSV file into DuckDB with header sanitization and numeric/date coercion."""
    df = None
    last_err: Exception | None = None
    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            df = pd.read_csv(file_path, encoding=encoding)
            break
        except UnicodeDecodeError as exc:
            last_err = exc
    if df is None:
        raise ValueError(f"Unable to decode CSV '{file_path.name}': {last_err}")

    cleaned_df, date_only_cols, orig_cols = _clean_dataframe(df)
    table_name = sanitize_identifier(file_path.stem, fallback="dataset", prefix_digit="t_")
    _register_dataframe_in_duckdb(conn, table_name, cleaned_df, date_only_cols)

    return IngestionResult(
        source_type="csv",
        source_label=file_path.name,
        table_sources={table_name: file_path.name},
        original_columns={table_name: orig_cols},
    )


_MATERIALIZE_SQLITE_MAX_ROWS = 250_000
_MATERIALIZE_POSTGRES_MAX_ROWS = 100_000


def _table_within_row_cap(
    conn: duckdb.DuckDBPyConnection,
    qualified_source: str,
    max_rows: int,
) -> bool:
    """Fast bounded check whether an attached external table fits within the in-memory cache cap."""
    row = conn.execute(
        f"SELECT COUNT(*) FROM (SELECT 1 FROM {qualified_source} LIMIT {max_rows + 1})"
    ).fetchone()
    return int(row[0]) <= max_rows


def ingest_sqlite(conn: duckdb.DuckDBPyConnection, sqlite_path: Path) -> IngestionResult:
    """Connect a SQLite database read-only into DuckDB (caching tables in memory when bounded)."""
    if not sqlite_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")

    resolved = sqlite_path.resolve()
    result = IngestionResult(source_type="sqlite", source_label=sqlite_path.name)

    # First read table names strictly in read-only URI mode.
    ro_uri = f"file:{resolved}?mode=ro"
    sq_conn = sqlite3.connect(ro_uri, uri=True)
    try:
        table_rows = sq_conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        raw_table_names = [row[0] for row in table_rows]
    finally:
        sq_conn.close()

    if not raw_table_names:
        raise ValueError(f"SQLite database '{sqlite_path.name}' contains no user tables.")

    used_names: list[str] = []
    # Prefer native DuckDB read-only SQLite attachment when the extension is available.
    attached_natively = False
    try:
        escaped_path = str(resolved).replace("'", "''")
        conn.execute("LOAD sqlite")
        conn.execute(f"ATTACH '{escaped_path}' AS ext_sqlite (TYPE sqlite, READ_ONLY)")
        attached_natively = True
    except duckdb.Error:
        attached_natively = False

    if attached_natively:
        all_materialized = True
        for raw_name in raw_table_names:
            safe_name = deduplicate_names(
                used_names + [sanitize_identifier(raw_name, fallback="table", prefix_digit="t_")]
            )[-1]
            used_names.append(safe_name)
            escaped_raw = raw_name.replace('"', '""')
            qualified = f'ext_sqlite."{escaped_raw}"'
            if _table_within_row_cap(conn, qualified, _MATERIALIZE_SQLITE_MAX_ROWS):
                conn.execute(f'CREATE OR REPLACE TABLE "{safe_name}" AS SELECT * FROM {qualified}')
            else:
                all_materialized = False
                conn.execute(f'CREATE OR REPLACE VIEW "{safe_name}" AS SELECT * FROM {qualified}')
            result.table_sources[safe_name] = raw_name
        if all_materialized:
            try:
                conn.execute("DETACH ext_sqlite")
            except duckdb.Error:
                pass
        return result

    # Offline / extension-free fallback: load read-only via SQLite URI into DuckDB tables.
    sq_conn = sqlite3.connect(ro_uri, uri=True)
    try:
        for raw_name in raw_table_names:
            escaped_raw = raw_name.replace('"', '""')
            df = pd.read_sql_query(f'SELECT * FROM "{escaped_raw}"', sq_conn)
            cleaned_df, date_only_cols, orig_cols = _clean_dataframe(df)
            safe_name = deduplicate_names(
                used_names + [sanitize_identifier(raw_name, fallback="table", prefix_digit="t_")]
            )[-1]
            used_names.append(safe_name)
            _register_dataframe_in_duckdb(conn, safe_name, cleaned_df, date_only_cols)
            result.table_sources[safe_name] = raw_name
            result.original_columns[safe_name] = orig_cols
    finally:
        sq_conn.close()

    return result


def ingest_postgres(conn: duckdb.DuckDBPyConnection, uri: str, schema: str = "public") -> IngestionResult:
    """Connect a PostgreSQL database read-only into DuckDB."""
    parsed = urlparse(uri)
    if parsed.scheme not in {"postgresql", "postgres", "postgresql+psycopg", "postgresql+psycopg2"}:
        raise ValueError("PostgreSQL URI must start with 'postgresql://' or 'postgres://'.")

    clean_pg_uri = uri.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    )
    label = f"{parsed.hostname or 'postgres'}/{parsed.path.lstrip('/') or 'db'}"
    result = IngestionResult(source_type="postgres", source_label=label)

    # Attempt native DuckDB read-only Postgres attach first.
    try:
        escaped_uri = clean_pg_uri.replace("'", "''")
        conn.execute("LOAD postgres")
        conn.execute(f"ATTACH '{escaped_uri}' AS ext_postgres (TYPE postgres, READ_ONLY)")
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_catalog = 'ext_postgres' AND table_schema = ?",
            [schema],
        ).fetchall()
        used_names: list[str] = []
        all_materialized = True
        for (raw_name,) in rows:
            safe_name = deduplicate_names(
                used_names + [sanitize_identifier(raw_name, fallback="table", prefix_digit="t_")]
            )[-1]
            used_names.append(safe_name)
            escaped_raw = raw_name.replace('"', '""')
            escaped_schema = schema.replace('"', '""')
            qualified = f'ext_postgres."{escaped_schema}"."{escaped_raw}"'
            if _table_within_row_cap(conn, qualified, _MATERIALIZE_POSTGRES_MAX_ROWS):
                conn.execute(f'CREATE OR REPLACE TABLE "{safe_name}" AS SELECT * FROM {qualified}')
            else:
                all_materialized = False
                conn.execute(f'CREATE OR REPLACE VIEW "{safe_name}" AS SELECT * FROM {qualified}')
            result.table_sources[safe_name] = raw_name
        if result.table_sources:
            if all_materialized:
                try:
                    conn.execute("DETACH ext_postgres")
                except duckdb.Error:
                    pass
            return result
    except duckdb.Error:
        pass

    # Fallback via SQLAlchemy read-only transaction.
    engine = create_engine(uri)
    try:
        insp = inspect(engine)
        table_names = insp.get_table_names(schema=schema)
        if not table_names:
            raise ValueError(f"No tables found in PostgreSQL schema '{schema}'.")
        used_names = []
        with engine.connect() as sa_conn:
            sa_conn = sa_conn.execution_options(postgresql_readonly=True)
            for raw_name in table_names:
                escaped_raw = raw_name.replace('"', '""')
                escaped_schema = schema.replace('"', '""')
                df = pd.read_sql_query(
                    text(f'SELECT * FROM "{escaped_schema}"."{escaped_raw}" LIMIT 50000'),
                    sa_conn,
                )
                cleaned_df, date_only_cols, orig_cols = _clean_dataframe(df)
                safe_name = deduplicate_names(
                    used_names + [sanitize_identifier(raw_name, fallback="table", prefix_digit="t_")]
                )[-1]
                used_names.append(safe_name)
                _register_dataframe_in_duckdb(conn, safe_name, cleaned_df, date_only_cols)
                result.table_sources[safe_name] = raw_name
                result.original_columns[safe_name] = orig_cols
    finally:
        engine.dispose()

    return result


def ingest_file(conn: duckdb.DuckDBPyConnection, file_path: Path) -> IngestionResult:
    """Dispatch ingestion based on file extension (.xlsx, .xlsm, .csv, .sqlite, .db)."""
    suffix = file_path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        return ingest_excel(conn, file_path)
    if suffix == ".csv":
        return ingest_csv(conn, file_path)
    if suffix in {".sqlite", ".sqlite3", ".db"}:
        return ingest_sqlite(conn, file_path)
    raise ValueError(f"Unsupported file type '{suffix}'. Supported: .xlsx, .csv, .sqlite, .db")
