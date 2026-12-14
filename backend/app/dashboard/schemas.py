"""Pydantic v2 contracts for Dashboard Studio, filters, surgical edits, and spike explanation."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class FilterDefinition(BaseModel):
    """Schema-inferred global filter available in the dashboard FilterBar."""

    id: str
    table: str
    column: str
    filter_type: Literal["date_range", "categorical", "numeric_range"]
    label: str
    options: list[Any] = Field(default_factory=list)
    min_val: str | int | float | None = None
    max_val: str | int | float | None = None


class ActiveFilter(BaseModel):
    """Concrete filter state applied to matching dashboard tables via AST rewriting."""

    table: str
    column: str
    filter_type: Literal["date_range", "categorical", "numeric_range"]
    values: list[Any] = Field(default_factory=list)
    min_val: str | int | float | None = None
    max_val: str | int | float | None = None
    source: Literal["global", "cross_filter"] = "global"


class DashboardWidget(BaseModel):
    """Single KPI or Plotly chart card inside a DashboardManifest."""

    id: str
    title: str
    kind: Literal["kpi", "chart"]
    col_span: Literal[3, 4, 6, 12] = 6
    base_sql: str | None = None
    effective_sql: str | None = None
    bound_tables: list[str] = Field(default_factory=list)
    chart_spec: dict[str, Any] | None = None
    plotly_figure: dict[str, Any] | None = None
    kpi_value: str | int | float | None = None
    kpi_delta: str | None = None
    insight_summary: str | None = None
    result_columns: list[str] = Field(default_factory=list)
    result_rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    retry_count: int = 0
    error: str | None = None


class DashboardManifest(BaseModel):
    """Full V2 Dashboard Studio state stored per session."""

    dashboard_id: str
    title: str
    description: str
    persona: str = "executive"
    filters: list[FilterDefinition] = Field(default_factory=list)
    active_filters: list[ActiveFilter] = Field(default_factory=list)
    widgets: list[DashboardWidget] = Field(default_factory=list)


class DashboardPatchOp(BaseModel):
    """Structured classification for surgical conversational dashboard edits."""

    action: Literal["add_widget", "modify_widget", "remove_widget", "add_filter", "regenerate_all"]
    target_widget_id: str | None = None
    instruction: str
    filter_column: str | None = None


class DriverContribution(BaseModel):
    """Single categorical dimension driver explaining a metric delta vs. baseline."""

    dimension: str
    value: str
    baseline_value: float
    selected_value: float
    delta: float
    pct_impact: float


class SpikeExplanation(BaseModel):
    """Grounded variance attribution + concise LLM narration for a clicked data point."""

    selected_x: str
    metric_column: str
    selected_metric_value: float
    baseline_metric_value: float
    delta: float
    pct_change: float | None = None
    drivers: list[DriverContribution] = Field(default_factory=list)
    narrative: str
