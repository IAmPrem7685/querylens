"""Zero-LLM global filter inference and SQLGlot AST subquery filter rewriting."""

from __future__ import annotations

import math
import time
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import duckdb
import sqlglot
from sqlglot import exp

from app.agent.chart_builder import build_plotly_figure
from app.agent.guardrails import validate_and_sanitize_sql
from app.agent.state import ChartSpec
from app.config import settings
from app.dashboard.schemas import ActiveFilter, DashboardManifest, DashboardWidget, FilterDefinition
from app.data.schemas import ColumnProfile, DatabaseProfile

if TYPE_CHECKING:
    from app.data.session_store import SessionData

_NUMERIC_PREFIXES = (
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
_TEMPORAL_PREFIXES = ("DATE", "TIMESTAMP", "TIME")
_PREFERRED_CAT_KEYWORDS = (
    "category",
    "region",
    "segment",
    "country",
    "status",
    "payment",
    "quarter",
    "department",
    "channel",
    "tier",
    "city",
    "type",
)
_IGNORED_CAT_TOKENS = ("email", "phone", "url", "link", "uuid", "hash", "name", "id")


def _human_label(name: str) -> str:
    return name.replace("_pct", " %").replace("_", " ").title()


def _is_id(name: str) -> bool:
    low = name.lower()
    return low == "id" or low.endswith("_id") or low.startswith("id_")


def _is_temporal(col: ColumnProfile) -> bool:
    upper = col.data_type.upper()
    if upper.startswith(_TEMPORAL_PREFIXES):
        return True
    return (
        upper == "VARCHAR"
        and col.distinct_count > 1
        and any(tok in col.name.lower() for tok in ("date", "timestamp", "created_at"))
    )


def _is_numeric(col: ColumnProfile) -> bool:
    return col.data_type.upper().startswith(_NUMERIC_PREFIXES)


def _to_json_scalar(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _fetch_distinct_options(
    conn: duckdb.DuckDBPyConnection | None,
    table_name: str,
    col: ColumnProfile,
) -> list[Any]:
    if conn is None:
        return list(col.sample_values)
    esc_tbl = table_name.replace('"', '""')
    esc_col = col.name.replace('"', '""')
    try:
        rows = conn.execute(
            f'SELECT DISTINCT "{esc_col}" FROM "{esc_tbl}" '
            f'WHERE "{esc_col}" IS NOT NULL ORDER BY "{esc_col}" ASC LIMIT 25'
        ).fetchall()
        return [_to_json_scalar(r[0]) for r in rows]
    except duckdb.Error:
        return list(col.sample_values)


def _fetch_date_bounds(
    conn: duckdb.DuckDBPyConnection | None,
    table_name: str,
    col: ColumnProfile,
) -> tuple[str | None, str | None]:
    if col.min_value is not None and col.max_value is not None:
        return str(col.min_value)[:10], str(col.max_value)[:10]
    if conn is None:
        return None, None
    esc_tbl = table_name.replace('"', '""')
    esc_col = col.name.replace('"', '""')
    try:
        row = conn.execute(
            f'SELECT MIN(CAST("{esc_col}" AS DATE)), MAX(CAST("{esc_col}" AS DATE)) FROM "{esc_tbl}"'
        ).fetchone()
        if row and row[0] is not None and row[1] is not None:
            return str(row[0])[:10], str(row[1])[:10]
    except duckdb.Error:
        pass
    return None, None


def infer_global_filters(
    profile: DatabaseProfile,
    conn: duckdb.DuckDBPyConnection | None = None,
    max_filters: int = 4,
) -> list[FilterDefinition]:
    """Infer up to 4 high-value filters (primary date + top categoricals + optional numeric)."""
    if not profile.tables:
        return []

    filters: list[FilterDefinition] = []
    seen_keys: set[tuple[str, str]] = set()

    # Prioritize larger fact tables first when picking primary date filter.
    tables_by_rows = sorted(profile.tables, key=lambda t: t.row_count, reverse=True)

    # 1. Primary date range filter
    for tbl in tables_by_rows:
        date_col = next((c for c in tbl.columns if _is_temporal(c)), None)
        if date_col is not None:
            min_d, max_d = _fetch_date_bounds(conn, tbl.name, date_col)
            filters.append(
                FilterDefinition(
                    id=f"{tbl.name}.{date_col.name}",
                    table=tbl.name,
                    column=date_col.name,
                    filter_type="date_range",
                    label=_human_label(date_col.name),
                    min_val=min_d,
                    max_val=max_d,
                )
            )
            seen_keys.add((tbl.name.lower(), date_col.name.lower()))
            break

    # 2. Top low-cardinality categorical filters (2..25 distinct values)
    cat_candidates: list[tuple[int, int, str, ColumnProfile]] = []
    for tbl in tables_by_rows:
        for col in tbl.columns:
            if (tbl.name.lower(), col.name.lower()) in seen_keys:
                continue
            if _is_id(col.name) or _is_numeric(col) or _is_temporal(col):
                continue
            if not (2 <= col.distinct_count <= 25):
                continue
            low = col.name.lower()
            if any(tok in low for tok in _IGNORED_CAT_TOKENS):
                continue
            pref_rank = next(
                (idx for idx, kw in enumerate(_PREFERRED_CAT_KEYWORDS) if kw in low),
                len(_PREFERRED_CAT_KEYWORDS),
            )
            cat_candidates.append((pref_rank, col.distinct_count, tbl.name, col))

    cat_candidates.sort(key=lambda item: (item[0], item[1]))
    for _, _, tbl_name, col in cat_candidates:
        if len(filters) >= max_filters:
            break
        options = _fetch_distinct_options(conn, tbl_name, col)
        filters.append(
            FilterDefinition(
                id=f"{tbl_name}.{col.name}",
                table=tbl_name,
                column=col.name,
                filter_type="categorical",
                label=_human_label(col.name),
                options=options,
            )
        )
        seen_keys.add((tbl_name.lower(), col.name.lower()))

    # 3. Optional numeric range filter if room remains
    if len(filters) < max_filters:
        for tbl in tables_by_rows:
            for col in tbl.columns:
                if len(filters) >= max_filters:
                    break
                if (tbl.name.lower(), col.name.lower()) in seen_keys:
                    continue
                if _is_id(col.name) or not _is_numeric(col) or col.distinct_count <= 2:
                    continue
                if col.min_value is not None and col.max_value is not None:
                    filters.append(
                        FilterDefinition(
                            id=f"{tbl.name}.{col.name}",
                            table=tbl.name,
                            column=col.name,
                            filter_type="numeric_range",
                            label=_human_label(col.name),
                            min_val=col.min_value,
                            max_val=col.max_value,
                        )
                    )
                    seen_keys.add((tbl.name.lower(), col.name.lower()))
                    break

    return filters[:max_filters]


def extract_bound_tables(sql: str) -> list[str]:
    """Parse base table names referenced in a SQL query via sqlglot, excluding CTE aliases."""
    if not sql or not sql.strip():
        return []
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except Exception:
        return []

    cte_names = {
        cte.alias_or_name.lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias_or_name
    }
    seen: list[str] = []
    for tbl in tree.find_all(exp.Table):
        name = (tbl.name or "").strip().lower()
        if name and name not in cte_names and name not in seen:
            seen.append(name)
    return seen


def _validate_iso_date(raw: str | int | float) -> str:
    text_val = str(raw).strip()
    try:
        parsed = date.fromisoformat(text_val)
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date filter value: {raw!r}") from exc
    return parsed.isoformat()


def _validate_number(raw: str | int | float) -> float:
    try:
        num = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid numeric filter value: {raw!r}") from exc
    if math.isnan(num) or math.isinf(num):
        raise ValueError(f"Invalid non-finite numeric filter value: {raw!r}")
    return num


def _to_literal_expr(value: Any) -> exp.Expression:
    if isinstance(value, bool):
        return exp.Boolean(this=value)
    if isinstance(value, int):
        return exp.Literal.number(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ValueError(f"Invalid float filter value: {value!r}")
        return exp.Literal.number(value)
    return exp.Literal.string(str(value))


def _build_predicate_for_filter(flt: ActiveFilter) -> exp.Expression | None:
    col_expr = exp.Column(this=exp.to_identifier(flt.column, quoted=True))

    if flt.filter_type == "categorical":
        if not flt.values:
            return None
        literals = [_to_literal_expr(v) for v in flt.values]
        return exp.In(this=col_expr, expressions=literals)

    if flt.filter_type == "date_range":
        conditions: list[exp.Expression] = []
        date_col = exp.Cast(this=col_expr, to=exp.DataType.build("DATE"))
        if flt.min_val is not None and str(flt.min_val).strip() != "":
            iso_min = _validate_iso_date(flt.min_val)
            conditions.append(
                exp.GTE(
                    this=date_col.copy(),
                    expression=exp.Cast(
                        this=exp.Literal.string(iso_min),
                        to=exp.DataType.build("DATE"),
                    ),
                )
            )
        if flt.max_val is not None and str(flt.max_val).strip() != "":
            iso_max = _validate_iso_date(flt.max_val)
            conditions.append(
                exp.LTE(
                    this=date_col.copy(),
                    expression=exp.Cast(
                        this=exp.Literal.string(iso_max),
                        to=exp.DataType.build("DATE"),
                    ),
                )
            )
        if not conditions:
            return None
        return conditions[0] if len(conditions) == 1 else exp.And(this=conditions[0], expression=conditions[1])

    if flt.filter_type == "numeric_range":
        conditions = []
        if flt.min_val is not None and str(flt.min_val).strip() != "":
            num_min = _validate_number(flt.min_val)
            conditions.append(exp.GTE(this=col_expr.copy(), expression=exp.Literal.number(num_min)))
        if flt.max_val is not None and str(flt.max_val).strip() != "":
            num_max = _validate_number(flt.max_val)
            conditions.append(exp.LTE(this=col_expr.copy(), expression=exp.Literal.number(num_max)))
        if not conditions:
            return None
        return conditions[0] if len(conditions) == 1 else exp.And(this=conditions[0], expression=conditions[1])

    raise ValueError(f"Unsupported filter_type: {flt.filter_type}")


def apply_filters_to_sql(
    base_sql: str,
    active_filters: list[ActiveFilter],
    schema_columns: dict[str, set[str]],
    default_limit: int = 5000,
    skip_base_validation: bool = False,
) -> str:
    """Deterministically inject ActiveFilters into matching exp.Table nodes via AST subqueries."""
    if skip_base_validation:
        candidate_sql = base_sql
    else:
        validation = validate_and_sanitize_sql(base_sql, default_limit=default_limit)
        if not validation.is_valid or not validation.safe_sql:
            raise ValueError(f"Cannot filter invalid base SQL: {validation.error}")
        candidate_sql = validation.safe_sql

    if not active_filters:
        if skip_base_validation:
            rechecked = validate_and_sanitize_sql(candidate_sql, default_limit=default_limit)
            if not rechecked.is_valid or not rechecked.safe_sql:
                raise ValueError(f"Cannot filter invalid base SQL: {rechecked.error}")
            return rechecked.safe_sql
        return candidate_sql

    normalized_schema = {
        tbl.lower(): {col.lower() for col in cols}
        for tbl, cols in schema_columns.items()
    }

    predicates_by_table: dict[str, list[exp.Expression]] = {}
    for flt in active_filters:
        tbl_key = flt.table.strip().lower()
        col_key = flt.column.strip().lower()
        if tbl_key not in normalized_schema:
            raise ValueError(f"Filter references unknown table '{flt.table}'.")
        if col_key not in normalized_schema[tbl_key]:
            raise ValueError(
                f"Filter references unknown column '{flt.column}' on table '{flt.table}'."
            )
        pred = _build_predicate_for_filter(flt)
        if pred is not None:
            predicates_by_table.setdefault(tbl_key, []).append(pred)

    if not predicates_by_table:
        return candidate_sql

    tree = sqlglot.parse_one(candidate_sql, read="duckdb")
    cte_names = {
        cte.alias_or_name.lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias_or_name
    }

    for tbl_node in list(tree.find_all(exp.Table)):
        tbl_name = (tbl_node.name or "").strip().lower()
        if not tbl_name or tbl_name in cte_names or tbl_name not in predicates_by_table:
            continue

        preds = predicates_by_table[tbl_name]
        combined = preds[0]
        for extra in preds[1:]:
            combined = exp.And(this=combined, expression=extra)

        alias_name = tbl_node.alias_or_name or tbl_node.name
        inner_table = exp.Table(
            this=tbl_node.this.copy(),
            db=tbl_node.args["db"].copy() if tbl_node.args.get("db") else None,
            catalog=tbl_node.args["catalog"].copy() if tbl_node.args.get("catalog") else None,
        )
        sub_select = exp.Select().select(exp.Star()).from_(inner_table).where(combined)
        subquery = exp.Subquery(
            this=sub_select,
            alias=exp.TableAlias(this=exp.to_identifier(alias_name, quoted=True)),
        )
        tbl_node.replace(subquery)

    rewritten_raw = tree.sql(dialect="duckdb")
    revalidated = validate_and_sanitize_sql(rewritten_raw, default_limit=default_limit)
    if not revalidated.is_valid or not revalidated.safe_sql:
        raise ValueError(f"Filtered SQL failed guardrail revalidation: {revalidated.error}")
    return revalidated.safe_sql


def _execute_widget_sql(
    conn: duckdb.DuckDBPyConnection,
    sql: str,
) -> tuple[list[str], list[dict[str, Any]]]:
    cur = conn.execute(sql)
    columns = [desc[0] for desc in cur.description] if cur.description else []
    raw_rows = cur.fetchall()
    rows = [
        {col: _to_json_scalar(val) for col, val in zip(columns, row)}
        for row in raw_rows
    ]
    return columns, rows


def refresh_dashboard_widgets(
    session: SessionData,
    manifest: DashboardManifest,
    active_filters: list[ActiveFilter],
    default_limit: int | None = None,
) -> tuple[DashboardManifest, list[str], float]:
    """Re-execute only widgets whose bound_tables intersect active or previously active filters."""
    limit = default_limit if default_limit is not None else settings.sql_default_limit
    schema_columns = {
        t.name.lower(): {c.name.lower() for c in t.columns}
        for t in session.profile.tables
    }
    dirty_tables = {f.table.lower() for f in active_filters} | {
        f.table.lower() for f in manifest.active_filters
    }

    started = time.perf_counter()
    updated_widgets: list[DashboardWidget] = []
    refreshed_ids: list[str] = []

    with session.lock:
        for widget in manifest.widgets:
            widget_tables = {t.lower() for t in (widget.bound_tables or extract_bound_tables(widget.base_sql or ""))}
            if not widget.base_sql or not (widget_tables & dirty_tables):
                updated_widgets.append(widget)
                continue

            refreshed_ids.append(widget.id)
            try:
                effective_sql = apply_filters_to_sql(
                    base_sql=widget.base_sql,
                    active_filters=active_filters,
                    schema_columns=schema_columns,
                    default_limit=limit,
                    skip_base_validation=True,
                )
                columns, rows = _execute_widget_sql(session.conn, effective_sql)

                if widget.kind == "kpi":
                    scalar_val = None
                    if rows and columns:
                        scalar_val = rows[0].get(columns[0])
                    plotly_fig = widget.plotly_figure
                    if widget.chart_spec:
                        spec = ChartSpec.model_validate(widget.chart_spec)
                        plotly_fig, resolved_spec = build_plotly_figure(spec, columns, rows)
                        updated_spec_dict = resolved_spec.model_dump()
                    else:
                        updated_spec_dict = widget.chart_spec
                    updated_widgets.append(
                        widget.model_copy(
                            update={
                                "effective_sql": effective_sql,
                                "bound_tables": list(widget_tables),
                                "kpi_value": scalar_val,
                                "chart_spec": updated_spec_dict,
                                "plotly_figure": plotly_fig,
                                "result_columns": columns,
                                "result_rows": rows[:500],
                                "row_count": len(rows),
                                "error": None,
                            }
                        )
                    )
                else:
                    raw_spec = widget.chart_spec or {
                        "chart_type": "table",
                        "title": widget.title,
                        "y_columns": [],
                        "insight_summary": widget.insight_summary or "",
                    }
                    spec = ChartSpec.model_validate(raw_spec)
                    plotly_fig, resolved_spec = build_plotly_figure(spec, columns, rows)
                    updated_widgets.append(
                        widget.model_copy(
                            update={
                                "effective_sql": effective_sql,
                                "bound_tables": list(widget_tables),
                                "chart_spec": resolved_spec.model_dump(),
                                "plotly_figure": plotly_fig,
                                "result_columns": columns,
                                "result_rows": rows[:500],
                                "row_count": len(rows),
                                "error": None,
                            }
                        )
                    )
            except Exception as exc:
                updated_widgets.append(
                    widget.model_copy(
                        update={
                            "error": str(exc),
                        }
                    )
                )

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    updated_manifest = manifest.model_copy(
        update={
            "active_filters": list(active_filters),
            "widgets": updated_widgets,
        }
    )
    return updated_manifest, refreshed_ids, elapsed_ms
