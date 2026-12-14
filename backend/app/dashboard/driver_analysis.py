"""Deterministic DuckDB variance driver attribution for 'Explain This Spike'."""

from __future__ import annotations

import statistics
from typing import TYPE_CHECKING, Any

import duckdb
import sqlglot
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from sqlglot import exp

from app.dashboard.filter_engine import apply_filters_to_sql, extract_bound_tables
from app.dashboard.schemas import ActiveFilter, DriverContribution, SpikeExplanation
from app.data.schemas import DatabaseProfile

if TYPE_CHECKING:
    from app.data.session_store import SessionData

_IGNORED_DIM_TOKENS = ("email", "phone", "url", "link", "uuid", "hash", "id")
_EXPLAIN_SYSTEM_PROMPT = """You are a concise data analyst explaining a metric spike or variance.
Given the verified baseline vs. selected point values and the top 3 mathematical categorical drivers computed in DuckDB, write a sharp 1-2 sentence explanation.
Strictly cite ONLY the exact numbers, percentages, dimensions, and categories provided. Never invent figures."""


def _find_select_projection(select_node: exp.Select, col_name: str) -> exp.Expression | None:
    target = col_name.lower()
    for proj in select_node.expressions:
        alias = proj.alias_or_name.lower() if proj.alias_or_name else ""
        if alias == target:
            return proj.this if isinstance(proj, exp.Alias) else proj
        if isinstance(proj, exp.Column) and proj.name.lower() == target:
            return proj
    return None


def _extract_agg_and_inner(expr: exp.Expression | None) -> tuple[str, exp.Expression]:
    if expr is None:
        return "SUM", exp.Literal.number(1)
    # Unwrap ROUND(SUM(x), 2) or CAST(SUM(x) AS DOUBLE)
    cur = expr
    for _ in range(3):
        if isinstance(cur, (exp.Round, exp.Cast)):
            cur = cur.this
        elif isinstance(cur, exp.Anonymous) and (cur.name or "").lower() == "round" and cur.expressions:
            cur = cur.expressions[0]
        else:
            break

    if isinstance(cur, exp.Sum):
        return "SUM", cur.this
    if isinstance(cur, exp.Avg):
        return "AVG", cur.this
    if isinstance(cur, exp.Count):
        return "COUNT", exp.Literal.number(1)
    if isinstance(cur, exp.Min):
        return "MIN", cur.this
    if isinstance(cur, exp.Max):
        return "MAX", cur.this
    return "SUM", cur


def _candidate_dimensions(
    profile: DatabaseProfile,
    table_aliases: dict[str, str],
    excluded_col: str,
) -> list[tuple[str, str, str]]:
    """Return (table_alias_or_name, column_name, display_dim_name) for categorical dimensions."""
    candidates: list[tuple[str, str, str]] = []
    seen_dims: set[str] = set()
    excluded = excluded_col.lower()

    for tbl in profile.tables:
        tbl_low = tbl.name.lower()
        if tbl_low not in table_aliases:
            continue
        alias = table_aliases[tbl_low]
        for col in tbl.columns:
            col_low = col.name.lower()
            if col_low == excluded or col_low == "id" or col_low.endswith("_id"):
                continue
            if any(tok in col_low for tok in _IGNORED_DIM_TOKENS):
                continue
            upper = col.data_type.upper()
            if upper not in {"VARCHAR", "BOOLEAN", "BOOL"}:
                continue
            if not (2 <= col.distinct_count <= 25):
                continue
            if col_low in seen_dims:
                continue
            seen_dims.add(col_low)
            candidates.append((alias, col.name, col.name))
    return candidates


def _table_alias_map(select_node: exp.Select) -> dict[str, str]:
    aliases: dict[str, str] = {}
    # Subqueries injected by apply_filters_to_sql wrap the real table with an outer alias.
    for sub in select_node.find_all(exp.Subquery):
        inner_tbl = sub.find(exp.Table)
        if inner_tbl and inner_tbl.name and sub.alias_or_name:
            aliases.setdefault(inner_tbl.name.lower(), sub.alias_or_name)
    for tbl in select_node.find_all(exp.Table):
        if tbl.find_ancestor(exp.Subquery) is not None:
            continue
        if tbl.name:
            aliases.setdefault(tbl.name.lower(), tbl.alias_or_name or tbl.name)
    return aliases


def compute_variance_drivers(
    session: SessionData,
    base_sql: str,
    active_filters: list[ActiveFilter],
    target_table: str | None,
    date_or_x_col: str,
    selected_x: str,
    metric_col: str,
    top_k: int = 3,
) -> tuple[float, float, float, float | None, list[DriverContribution]]:
    """Compute baseline vs. selected-point metric and top categorical drivers in DuckDB."""
    schema_columns = {
        t.name.lower(): {c.name.lower() for c in t.columns}
        for t in session.profile.tables
    }
    effective_sql = apply_filters_to_sql(
        base_sql=base_sql,
        active_filters=active_filters,
        schema_columns=schema_columns,
    )

    with session.lock:
        cur = session.conn.execute(effective_sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]

    if not rows or date_or_x_col not in cols or metric_col not in cols:
        raise ValueError(
            f"Cannot compute drivers: columns '{date_or_x_col}' / '{metric_col}' not found in query results."
        )

    selected_str = str(selected_x)
    selected_vals: list[float] = []
    other_vals: list[float] = []
    for row in rows:
        raw_x = row.get(date_or_x_col)
        raw_m = row.get(metric_col)
        if raw_m is None:
            continue
        m_float = float(raw_m)
        if str(raw_x) == selected_str:
            selected_vals.append(m_float)
        else:
            other_vals.append(m_float)

    if not selected_vals:
        raise ValueError(f"Selected point '{selected_x}' not found in '{date_or_x_col}'.")

    selected_metric_val = round(sum(selected_vals), 4)
    baseline_metric_val = round(
        statistics.mean(other_vals) if other_vals else selected_metric_val,
        4,
    )
    overall_delta = round(selected_metric_val - baseline_metric_val, 4)
    pct_change = (
        round((overall_delta / abs(baseline_metric_val)) * 100.0, 2)
        if baseline_metric_val != 0
        else None
    )

    # Parse effective_sql to build a row-level base relation preserving filters & joins.
    tree = sqlglot.parse_one(effective_sql, read="duckdb")
    if not isinstance(tree, exp.Select):
        return selected_metric_val, baseline_metric_val, overall_delta, pct_change, []

    x_expr = _find_select_projection(tree, date_or_x_col)
    m_proj = _find_select_projection(tree, metric_col)
    agg_kind, inner_metric_expr = _extract_agg_and_inner(m_proj)
    if x_expr is None:
        return selected_metric_val, baseline_metric_val, overall_delta, pct_change, []

    aliases = _table_alias_map(tree)
    if target_table and target_table.lower() not in aliases:
        for t in extract_bound_tables(base_sql):
            aliases.setdefault(t, t)

    dims = _candidate_dimensions(session.profile, aliases, excluded_col=date_or_x_col)
    if not dims:
        return selected_metric_val, baseline_metric_val, overall_delta, pct_change, []

    # Build row-level SELECT reusing WITH/FROM/JOIN/WHERE without GROUP BY/ORDER BY/LIMIT.
    row_select = tree.copy()
    row_select.set("group", None)
    row_select.set("having", None)
    row_select.set("order", None)
    row_select.set("limit", None)
    row_select.set("distinct", None)

    projections: list[exp.Expression] = [
        exp.alias_(
            exp.Cast(this=x_expr.copy(), to=exp.DataType.build("VARCHAR")),
            "__x_val",
            quoted=True,
        ),
        exp.alias_(
            exp.Cast(this=inner_metric_expr.copy(), to=exp.DataType.build("DOUBLE")),
            "__m_val",
            quoted=True,
        ),
    ]
    for idx, (tbl_alias, col_name, _) in enumerate(dims):
        dim_col = exp.Column(
            this=exp.to_identifier(col_name, quoted=True),
            table=exp.to_identifier(tbl_alias, quoted=True),
        )
        projections.append(
            exp.alias_(
                exp.Cast(this=dim_col, to=exp.DataType.build("VARCHAR")),
                f"__dim_{idx}",
                quoted=True,
            )
        )
    row_select.set("expressions", projections)
    row_sql = row_select.sql(dialect="duckdb")

    drivers: list[DriverContribution] = []
    with session.lock:
        for idx, (_, _, display_dim) in enumerate(dims):
            dim_col_ref = f'"__dim_{idx}"'
            if agg_kind in {"SUM", "COUNT"}:
                agg_expr = "SUM(__m_val)" if agg_kind == "SUM" else "COUNT(*)"
                query = (
                    f"WITH _base AS ({row_sql}), "
                    f"_per_slice AS ("
                    f"  SELECT {dim_col_ref} AS dim_val, __x_val, {agg_expr} AS metric_val "
                    f"  FROM _base WHERE {dim_col_ref} IS NOT NULL "
                    f"  GROUP BY {dim_col_ref}, __x_val"
                    f"), "
                    f"_sel AS ("
                    f"  SELECT dim_val, SUM(metric_val) AS sel_val "
                    f"  FROM _per_slice WHERE __x_val = ? GROUP BY dim_val"
                    f"), "
                    f"_base_avg AS ("
                    f"  SELECT dim_val, AVG(metric_val) AS base_val "
                    f"  FROM _per_slice WHERE __x_val <> ? GROUP BY dim_val"
                    f") "
                    f"SELECT COALESCE(s.dim_val, b.dim_val) AS dim_val, "
                    f"COALESCE(b.base_val, 0.0) AS base_val, "
                    f"COALESCE(s.sel_val, 0.0) AS sel_val "
                    f"FROM _sel s FULL OUTER JOIN _base_avg b ON s.dim_val = b.dim_val"
                )
            else:
                fn = agg_kind if agg_kind in {"AVG", "MIN", "MAX"} else "AVG"
                query = (
                    f"WITH _base AS ({row_sql}), "
                    f"_sel AS ("
                    f"  SELECT {dim_col_ref} AS dim_val, {fn}(__m_val) AS sel_val "
                    f"  FROM _base WHERE {dim_col_ref} IS NOT NULL AND __x_val = ? "
                    f"  GROUP BY {dim_col_ref}"
                    f"), "
                    f"_base_avg AS ("
                    f"  SELECT {dim_col_ref} AS dim_val, {fn}(__m_val) AS base_val "
                    f"  FROM _base WHERE {dim_col_ref} IS NOT NULL AND __x_val <> ? "
                    f"  GROUP BY {dim_col_ref}"
                    f") "
                    f"SELECT COALESCE(s.dim_val, b.dim_val) AS dim_val, "
                    f"COALESCE(b.base_val, 0.0) AS base_val, "
                    f"COALESCE(s.sel_val, 0.0) AS sel_val "
                    f"FROM _sel s FULL OUTER JOIN _base_avg b ON s.dim_val = b.dim_val"
                )
            try:
                dim_rows = session.conn.execute(query, [selected_str, selected_str]).fetchall()
            except duckdb.Error:
                continue

            for dim_val, base_v, sel_v in dim_rows:
                base_f = round(float(base_v or 0.0), 2)
                sel_f = round(float(sel_v or 0.0), 2)
                delta = round(sel_f - base_f, 2)
                if overall_delta != 0:
                    pct_imp = round((delta / abs(overall_delta)) * 100.0, 1)
                else:
                    pct_imp = 0.0
                drivers.append(
                    DriverContribution(
                        dimension=display_dim,
                        value=str(dim_val),
                        baseline_value=base_f,
                        selected_value=sel_f,
                        delta=delta,
                        pct_impact=pct_imp,
                    )
                )

    drivers.sort(key=lambda d: abs(d.delta), reverse=True)
    return selected_metric_val, baseline_metric_val, overall_delta, pct_change, drivers[:top_k]


def explain_spike(
    session: SessionData,
    base_sql: str,
    active_filters: list[ActiveFilter],
    target_table: str | None,
    date_or_x_col: str,
    selected_x: str,
    metric_col: str,
    llm: BaseChatModel | None = None,
) -> SpikeExplanation:
    """Compute grounded DuckDB drivers and narrate the top 3 drivers concisely."""
    sel_val, base_val, delta, pct_change, top_drivers = compute_variance_drivers(
        session=session,
        base_sql=base_sql,
        active_filters=active_filters,
        target_table=target_table,
        date_or_x_col=date_or_x_col,
        selected_x=selected_x,
        metric_col=metric_col,
        top_k=3,
    )

    if top_drivers:
        top_desc = "; ".join(
            f"{d.dimension}={d.value} ({'+' if d.delta >= 0 else ''}{d.delta:,.2f} vs baseline {d.baseline_value:,.2f})"
            for d in top_drivers
        )
    else:
        top_desc = "No secondary categorical dimensions available to decompose variance."

    fallback_narrative = (
        f"For {date_or_x_col} = '{selected_x}', {metric_col} was {sel_val:,.2f} "
        f"vs. a baseline of {base_val:,.2f} ({'+' if delta >= 0 else ''}{delta:,.2f}"
        f"{f', {pct_change:+.1f}%' if pct_change is not None else ''}). "
        f"Top drivers: {top_desc}."
    )

    narrative = fallback_narrative
    if llm is not None and top_drivers:
        pct_text = f"{pct_change:+.1f}%" if pct_change is not None else "N/A"
        prompt = (
            f"Point: {date_or_x_col} = {selected_x}\n"
            f"Metric: {metric_col}\n"
            f"Selected Value: {sel_val:,.2f}\n"
            f"Baseline Average: {base_val:,.2f}\n"
            f"Delta: {delta:+.2f} ({pct_text})\n"
            f"Top 3 Verified Drivers:\n"
            + "\n".join(
                f"- {d.dimension}='{d.value}': selected={d.selected_value:,.2f}, "
                f"baseline={d.baseline_value:,.2f}, delta={d.delta:+.2f}, impact={d.pct_impact:+.1f}%"
                for d in top_drivers
            )
        )
        try:
            resp = llm.invoke(
                [
                    SystemMessage(content=_EXPLAIN_SYSTEM_PROMPT),
                    HumanMessage(content=prompt),
                ]
            )
            content = getattr(resp, "content", None)
            if isinstance(content, list):
                text_parts = [p.get("text", "") for p in content if isinstance(p, dict)]
                content = " ".join(text_parts).strip()
            if isinstance(content, str) and content.strip():
                narrative = content.strip()
        except Exception:
            narrative = fallback_narrative

    return SpikeExplanation(
        selected_x=str(selected_x),
        metric_column=metric_col,
        selected_metric_value=sel_val,
        baseline_metric_value=base_val,
        delta=delta,
        pct_change=pct_change,
        drivers=top_drivers,
        narrative=narrative,
    )
