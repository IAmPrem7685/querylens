"""LangGraph AgentState and Pydantic structured output schemas."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


class RouterDecision(BaseModel):
    """Structured output for the intent routing node."""

    intent: Literal["analytics", "clarify", "out_of_scope"]
    clarification_message: str | None = Field(
        default=None,
        description="Polite question to ask the user when intent is 'clarify' or 'out_of_scope'.",
    )
    relevant_tables: list[str] = Field(
        default_factory=list,
        description="Table names needed to answer the user's analytics question.",
    )


class SQLGenerationOutput(BaseModel):
    """Structured output for the DuckDB SQL generation node."""

    sql_query: str = Field(description="Single read-only DuckDB SELECT or WITH ... SELECT query.")
    sql_reasoning: str = Field(
        description="Concise 1-2 sentence explanation of how the SQL answers the prompt."
    )


class ChartSpec(BaseModel):
    """Structured visualization specification produced by the LLM (no raw data values)."""

    chart_type: Literal["bar", "line", "scatter", "pie", "histogram", "heatmap", "kpi", "table"]
    x_column: str | None = None
    y_columns: list[str] = Field(default_factory=list)
    color_column: str | None = None
    title: str
    x_label: str | None = None
    y_label: str | None = None
    sort_by: str | None = None
    insight_summary: str


class AgentState(TypedDict):
    """Typed state passed through the QueryLens LangGraph workflow."""

    session_id: str
    user_prompt: str
    chat_history: list[dict[str, Any]]
    database_profile: str
    intent: Literal["analytics", "clarify", "out_of_scope"]
    clarification_message: str | None
    selected_tables: list[str]
    sql_query: str | None
    sql_reasoning: str | None
    validation_error: str | None
    execution_error: str | None
    result_columns: list[str]
    result_rows: list[dict[str, Any]]
    row_count: int
    chart_spec: dict[str, Any] | None
    plotly_figure: dict[str, Any] | None
    insight_summary: str | None
    retry_count: int
    retry_history: list[dict[str, Any]]
    execution_time_ms: float | None


def create_initial_state(
    session_id: str,
    user_prompt: str,
    database_profile: str,
    chat_history: list[dict[str, Any]] | None = None,
) -> AgentState:
    """Create a fully populated initial AgentState."""
    return AgentState(
        session_id=session_id,
        user_prompt=user_prompt,
        chat_history=chat_history or [],
        database_profile=database_profile,
        intent="analytics",
        clarification_message=None,
        selected_tables=[],
        sql_query=None,
        sql_reasoning=None,
        validation_error=None,
        execution_error=None,
        result_columns=[],
        result_rows=[],
        row_count=0,
        chart_spec=None,
        plotly_figure=None,
        insight_summary=None,
        retry_count=0,
        retry_history=[],
        execution_time_ms=None,
    )
