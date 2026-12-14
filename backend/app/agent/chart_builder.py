"""Deterministic Plotly JSON builder that binds SQL query results to a validated ChartSpec."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from app.agent.state import ChartSpec

_COLOR_PALETTE = [
    "#2563EB",
    "#0EA5E9",
    "#10B981",
    "#F59E0B",
    "#8B5CF6",
    "#EC4899",
    "#14B8A6",
    "#F97316",
]


def _to_python_scalar(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return None
    if hasattr(val, "item"):  # numpy scalar -> Python scalar
        val = val.item()
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    return val


def _col_values(df: pd.DataFrame, col: str) -> list[Any]:
    return [_to_python_scalar(v) for v in df[col].tolist()]


def _is_numeric_value(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _apply_sort(df: pd.DataFrame, sort_by: str | None) -> pd.DataFrame:
    if not sort_by or df.empty:
        return df
    parts = sort_by.strip().split()
    col_name = parts[0]
    if col_name not in df.columns:
        return df
    ascending = True
    if len(parts) > 1 and parts[1].lower() in {"desc", "descending"}:
        ascending = False
    try:
        return df.sort_values(by=col_name, ascending=ascending, kind="mergesort")
    except TypeError:
        return df


def _base_layout(
    title: str,
    x_label: str | None = None,
    y_label: str | None = None,
) -> dict[str, Any]:
    layout: dict[str, Any] = {
        "title": {"text": title},
        "autosize": True,
        "template": "plotly_white",
        "margin": {"l": 56, "r": 24, "t": 56, "b": 56},
        "colorway": list(_COLOR_PALETTE),
    }
    if x_label:
        layout["xaxis"] = {"title": {"text": x_label}}
    if y_label:
        layout["yaxis"] = {"title": {"text": y_label}}
    return layout


def _build_table_figure(
    columns: list[str],
    df: pd.DataFrame,
    title: str,
) -> dict[str, Any]:
    header_vals = list(columns)
    cell_vals = [_col_values(df, col) for col in columns] if not df.empty else [[] for _ in columns]
    trace: dict[str, Any] = {
        "type": "table",
        "header": {
            "values": header_vals,
            "fill": {"color": "#1E293B"},
            "font": {"color": "#FFFFFF", "size": 12},
            "align": "left",
        },
        "cells": {
            "values": cell_vals,
            "fill": {"color": ["#F8FAFC", "#FFFFFF"]},
            "font": {"color": "#0F172A", "size": 12},
            "align": "left",
        },
    }
    layout = _base_layout(title=title)
    if df.empty:
        layout["annotations"] = [
            {
                "text": "Query returned 0 rows.",
                "xref": "paper",
                "yref": "paper",
                "x": 0.5,
                "y": 0.5,
                "showarrow": False,
                "font": {"size": 14, "color": "#64748B"},
            }
        ]
    return {"data": [trace], "layout": layout}


def _build_kpi_figure(
    col: str,
    value: int | float,
    title: str,
) -> dict[str, Any]:
    trace: dict[str, Any] = {
        "type": "indicator",
        "mode": "number",
        "value": _to_python_scalar(value),
        "title": {"text": col.replace("_", " ").title()},
        "number": {"valueformat": ",.2f" if isinstance(value, float) and not value.is_integer() else ","},
    }
    layout = _base_layout(title=title)
    layout["margin"] = {"l": 24, "r": 24, "t": 64, "b": 24}
    return {"data": [trace], "layout": layout}


def _columns_exist(spec: ChartSpec, available: set[str]) -> bool:
    if spec.x_column is not None and spec.x_column not in available:
        return False
    if any(col not in available for col in spec.y_columns):
        return False
    if spec.color_column is not None and spec.color_column not in available:
        return False
    return True


def _build_cartesian_traces(
    chart_type: str,
    df: pd.DataFrame,
    x_col: str,
    y_cols: list[str],
    color_col: str | None,
) -> list[dict[str, Any]]:
    plotly_type = "scatter" if chart_type in {"line", "scatter"} else "bar"
    mode = "lines+markers" if chart_type == "line" else ("markers" if chart_type == "scatter" else None)

    traces: list[dict[str, Any]] = []
    if color_col and len(y_cols) == 1:
        y_col = y_cols[0]
        # Preserve group appearance order.
        seen_groups: list[Any] = []
        for g in df[color_col].tolist():
            py_g = _to_python_scalar(g)
            if py_g not in seen_groups:
                seen_groups.append(py_g)
        for group_val in seen_groups:
            if group_val is None:
                sub = df[df[color_col].isna()]
                label = "Unknown"
            else:
                sub = df[df[color_col] == group_val]
                label = str(group_val)
            trace: dict[str, Any] = {
                "type": plotly_type,
                "name": label,
                "x": _col_values(sub, x_col),
                "y": _col_values(sub, y_col),
            }
            if mode:
                trace["mode"] = mode
            traces.append(trace)
        return traces

    for y_col in y_cols:
        trace = {
            "type": plotly_type,
            "name": y_col,
            "x": _col_values(df, x_col),
            "y": _col_values(df, y_col),
        }
        if mode:
            trace["mode"] = mode
        traces.append(trace)
    return traces


def build_plotly_figure(
    spec: ChartSpec,
    result_columns: list[str],
    result_rows: list[dict[str, Any]],
) -> tuple[dict[str, Any], ChartSpec]:
    """Validate ChartSpec against result_columns and deterministically build Plotly JSON.

    Returns (plotly_figure, resolved_chart_spec). Falls back to KPI or table whenever
    appropriate or when any referenced column is invalid.
    """
    if not result_columns or not result_rows:
        fallback = spec.model_copy(update={"chart_type": "table"})
        empty_df = pd.DataFrame(columns=result_columns)
        return _build_table_figure(result_columns, empty_df, spec.title), fallback

    df = pd.DataFrame(result_rows, columns=result_columns)
    available = set(result_columns)

    # Single scalar output -> KPI card when numeric.
    if len(result_rows) == 1 and len(result_columns) == 1:
        scalar_col = result_columns[0]
        scalar_val = _to_python_scalar(result_rows[0].get(scalar_col))
        if _is_numeric_value(scalar_val):
            resolved = spec.model_copy(
                update={
                    "chart_type": "kpi",
                    "x_column": None,
                    "y_columns": [scalar_col],
                    "color_column": None,
                }
            )
            return _build_kpi_figure(scalar_col, scalar_val, spec.title), resolved
        fallback = spec.model_copy(update={"chart_type": "table"})
        return _build_table_figure(result_columns, df, spec.title), fallback

    # Zero-hallucination column existence check.
    if not _columns_exist(spec, available):
        fallback = spec.model_copy(update={"chart_type": "table"})
        return _build_table_figure(result_columns, df, spec.title), fallback

    df = _apply_sort(df, spec.sort_by)
    chart_type = spec.chart_type

    if chart_type == "kpi":
        target_col = spec.y_columns[0] if spec.y_columns else result_columns[0]
        scalar_val = _to_python_scalar(df.iloc[0][target_col])
        if len(df) == 1 and _is_numeric_value(scalar_val):
            resolved = spec.model_copy(update={"y_columns": [target_col]})
            return _build_kpi_figure(target_col, scalar_val, spec.title), resolved
        fallback = spec.model_copy(update={"chart_type": "table"})
        return _build_table_figure(result_columns, df, spec.title), fallback

    if chart_type in {"bar", "line", "scatter"}:
        if not spec.x_column or not spec.y_columns:
            fallback = spec.model_copy(update={"chart_type": "table"})
            return _build_table_figure(result_columns, df, spec.title), fallback
        traces = _build_cartesian_traces(
            chart_type=chart_type,
            df=df,
            x_col=spec.x_column,
            y_cols=spec.y_columns,
            color_col=spec.color_column,
        )
        y_title = spec.y_label or (", ".join(spec.y_columns) if len(spec.y_columns) == 1 else "Value")
        layout = _base_layout(
            title=spec.title,
            x_label=spec.x_label or spec.x_column,
            y_label=y_title,
        )
        if chart_type == "bar" and (spec.color_column or len(spec.y_columns) > 1):
            layout["barmode"] = "group"
        return {"data": traces, "layout": layout}, spec

    if chart_type == "pie":
        if not spec.x_column or len(spec.y_columns) < 1:
            fallback = spec.model_copy(update={"chart_type": "table"})
            return _build_table_figure(result_columns, df, spec.title), fallback
        trace = {
            "type": "pie",
            "labels": _col_values(df, spec.x_column),
            "values": _col_values(df, spec.y_columns[0]),
            "textinfo": "label+percent",
            "hole": 0.35,
        }
        layout = _base_layout(title=spec.title)
        return {"data": [trace], "layout": layout}, spec

    if chart_type == "histogram":
        hist_col = spec.x_column or (spec.y_columns[0] if spec.y_columns else None)
        if not hist_col:
            fallback = spec.model_copy(update={"chart_type": "table"})
            return _build_table_figure(result_columns, df, spec.title), fallback
        trace = {
            "type": "histogram",
            "x": _col_values(df, hist_col),
            "name": hist_col,
        }
        layout = _base_layout(
            title=spec.title,
            x_label=spec.x_label or hist_col,
            y_label=spec.y_label or "Count",
        )
        return {"data": [trace], "layout": layout}, spec

    if chart_type == "heatmap":
        x_col = spec.x_column
        y_axis_col = spec.color_column
        z_col = spec.y_columns[0] if spec.y_columns else None
        # Also allow y_columns=[y_category, z_metric] when color_column is omitted.
        if y_axis_col is None and len(spec.y_columns) >= 2:
            y_axis_col = spec.y_columns[0]
            z_col = spec.y_columns[1]
        if not x_col or not y_axis_col or not z_col:
            fallback = spec.model_copy(update={"chart_type": "table"})
            return _build_table_figure(result_columns, df, spec.title), fallback

        pivot = df.pivot_table(index=y_axis_col, columns=x_col, values=z_col, aggfunc="mean")
        z_matrix = [
            [_to_python_scalar(v) for v in row]
            for row in pivot.values.tolist()
        ]
        trace = {
            "type": "heatmap",
            "x": [_to_python_scalar(c) for c in pivot.columns.tolist()],
            "y": [_to_python_scalar(i) for i in pivot.index.tolist()],
            "z": z_matrix,
            "colorscale": "Blues",
        }
        layout = _base_layout(
            title=spec.title,
            x_label=spec.x_label or x_col,
            y_label=spec.y_label or y_axis_col,
        )
        return {"data": [trace], "layout": layout}, spec

    # Default / explicit table
    resolved_table = spec if chart_type == "table" else spec.model_copy(update={"chart_type": "table"})
    return _build_table_figure(result_columns, df, spec.title), resolved_table
