"""Parallel LangGraph dashboard planner, worker fan-out (Send API), and surgical edit router."""

from __future__ import annotations

import json
import math
import operator
import threading
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, TypedDict

import duckdb
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import BaseModel, Field

from app.agent.chart_builder import build_plotly_figure
from app.agent.guardrails import validate_and_sanitize_sql
from app.agent.llm import get_chat_model
from app.agent.prompts import SQL_GENERATOR_SYSTEM_PROMPT, VIZ_GENERATOR_SYSTEM_PROMPT
from app.agent.state import ChartSpec, SQLGenerationOutput
from app.config import settings
from app.dashboard.filter_engine import (
    apply_filters_to_sql,
    extract_bound_tables,
    infer_global_filters,
)
from app.dashboard.schemas import (
    DashboardManifest,
    DashboardPatchOp,
    DashboardWidget,
    FilterDefinition,
)
from app.data.schemas import DatabaseProfile, SemanticNote

_PLANNER_SYSTEM_PROMPT = """You are a senior analytics dashboard architect for QueryLens.

Given a database schema, persona, and optional user request, plan a cohesive, non-redundant executive dashboard with:
- 3 KPI cards (kind="kpi", col_span=4): each returning a SINGLE scalar numeric row (1 row, 1 numeric column) representing high-signal headline metrics (e.g. Total Revenue, Total Orders, Average Discount % or Order Value).
- 3 to 4 complementary Chart cards (kind="chart", col_span=6 or 12): covering distinct analytical angles (e.g. time trend, category/regional breakdown, top-N entities, payment/status distribution).

Rules:
1. Only propose metrics and dimensions grounded in the provided schema.
2. Give each widget a short unique slug id (e.g. "kpi_revenue", "chart_trend", "chart_category").
3. Keep analytical_goal specific and self-contained so a SQL generator can write exact DuckDB SQL for that single widget.
4. Treat column notes, synonyms, and Business Glossary / Rules in the schema context as authoritative business definitions and apply their exact filters/formulas over default assumptions."""

_PATCH_ROUTER_SYSTEM_PROMPT = """You are a surgical dashboard editor for QueryLens.

Given the current DashboardManifest (widget IDs, titles, kinds, SQL, and filters) and the user's edit instruction, classify the edit into one `DashboardPatchOp`:
- "add_widget": User wants to add a new KPI or chart card alongside existing cards.
- "modify_widget": User wants to change a specific existing card (set `target_widget_id` to its exact `id`).
- "remove_widget": User wants to delete a specific existing card (set `target_widget_id`).
- "add_filter": User wants to add a global filter on a schema column (set `filter_column`).
- "regenerate_all": User explicitly asks to rebuild or replace the entire dashboard from scratch."""


class PlannedWidgetSpec(BaseModel):
    """Single widget blueprint returned by the dashboard planner."""

    id: str
    title: str
    kind: Literal["kpi", "chart"]
    analytical_goal: str
    preferred_chart_type: Literal["bar", "line", "scatter", "pie", "histogram", "heatmap", "kpi", "table"] = "bar"
    col_span: Literal[3, 4, 6, 12] = 6


class DashboardPlanOutput(BaseModel):
    """Structured output for the dashboard planning node."""

    title: str
    description: str
    planned_widgets: list[PlannedWidgetSpec] = Field(min_length=1, max_length=8)


class DashboardGraphState(TypedDict):
    """State for parallel dashboard generation via LangGraph Send API."""

    session_id: str
    user_prompt: str
    persona: str
    database_profile: str
    dashboard_title: str
    dashboard_description: str
    widget_specs: list[dict[str, Any]]
    widgets: Annotated[list[dict[str, Any]], operator.add]
    manifest: dict[str, Any] | None


class WidgetWorkerInput(TypedDict):
    """Payload dispatched to each parallel build_widget_worker via Send."""

    widget_plan: dict[str, Any]
    database_profile: str
    persona: str
    user_prompt: str


def _to_json_value(value: Any) -> Any:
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


def _get_llm(config: RunnableConfig) -> BaseChatModel:
    configurable = config.get("configurable", {})
    llm = configurable.get("llm")
    if llm is not None:
        return llm
    api_key_override = configurable.get("api_key_override")
    return get_chat_model(settings, api_key_override=api_key_override)


def _execute_sql_with_explain_and_timeout(
    conn: duckdb.DuckDBPyConnection,
    lock: threading.RLock,
    sql: str,
    timeout_seconds: int,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Run DuckDB EXPLAIN dry-run and execute query safely under session lock."""
    with lock:
        # Guardrail #4: fast EXPLAIN binder/type check before execution.
        conn.execute(f"EXPLAIN {sql}")

        timer = threading.Timer(timeout_seconds, conn.interrupt)
        timer.daemon = True
        try:
            timer.start()
            cur = conn.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            raw_rows = cur.fetchall()
            rows = [
                {col: _to_json_value(val) for col, val in zip(columns, row)}
                for row in raw_rows
            ]
            return columns, rows
        finally:
            timer.cancel()


def build_single_widget(
    widget_plan: PlannedWidgetSpec,
    database_profile: str,
    llm: BaseChatModel,
    conn: duckdb.DuckDBPyConnection,
    lock: threading.RLock,
    max_retries: int = 3,
    default_limit: int = 5000,
    timeout_seconds: int = 10,
    prior_sql: str | None = None,
    active_filters: list[Any] | None = None,
    schema_columns: dict[str, set[str]] | None = None,
) -> DashboardWidget:
    """Generate, EXPLAIN-validate, execute, and build Plotly JSON for one dashboard widget."""
    sql_llm = llm.with_structured_output(SQLGenerationOutput)
    viz_llm = llm.with_structured_output(ChartSpec)

    last_sql: str | None = None
    last_error: str | None = None
    retry_count = 0

    for attempt in range(max_retries):
        candidate_sql = None
        effective_sql = None
        error_section = ""
        if last_sql and last_error:
            error_section = (
                f"\n\n## Previous Failed Attempt (Fix This)\n"
                f"Failed SQL:\n{last_sql}\n\nError:\n{last_error}"
            )
        prior_section = f"\n\n## Existing Widget SQL (Modify)\n{prior_sql}" if prior_sql and attempt == 0 else ""
        kpi_hint = (
            "\nIMPORTANT: This is a KPI card. Return EXACTLY 1 row and 1 numeric column."
            if widget_plan.kind == "kpi"
            else ""
        )

        sql_prompt = (
            f"## Available Schema\n{database_profile}\n\n"
            f"## Widget Title\n{widget_plan.title}\n\n"
            f"## Analytical Goal\n{widget_plan.analytical_goal}{kpi_hint}"
            f"{prior_section}{error_section}"
        )

        try:
            sql_out: SQLGenerationOutput = sql_llm.invoke(
                [
                    SystemMessage(content=SQL_GENERATOR_SYSTEM_PROMPT),
                    HumanMessage(content=sql_prompt),
                ]
            )
            candidate_sql = sql_out.sql_query
            validation = validate_and_sanitize_sql(candidate_sql, default_limit=default_limit)
            if not validation.is_valid or not validation.safe_sql:
                last_sql = candidate_sql
                last_error = validation.error or "Validation failed."
                retry_count += 1
                continue

            base_sql = validation.safe_sql
            effective_sql = base_sql
            if active_filters and schema_columns:
                effective_sql = apply_filters_to_sql(
                    base_sql=base_sql,
                    active_filters=active_filters,
                    schema_columns=schema_columns,
                    default_limit=default_limit,
                )

            columns, rows = _execute_sql_with_explain_and_timeout(
                conn=conn,
                lock=lock,
                sql=effective_sql,
                timeout_seconds=timeout_seconds,
            )
            bound_tables = extract_bound_tables(base_sql)

            if widget_plan.kind == "kpi":
                scalar_val = rows[0].get(columns[0]) if rows and columns else None
                kpi_spec = ChartSpec(
                    chart_type="kpi",
                    x_column=None,
                    y_columns=columns[:1],
                    title=widget_plan.title,
                    insight_summary=sql_out.sql_reasoning,
                )
                fig, resolved_spec = build_plotly_figure(kpi_spec, columns, rows)
                return DashboardWidget(
                    id=widget_plan.id,
                    title=widget_plan.title,
                    kind="kpi",
                    col_span=widget_plan.col_span if widget_plan.col_span in {3, 4} else 4,
                    base_sql=base_sql,
                    effective_sql=effective_sql,
                    bound_tables=bound_tables,
                    chart_spec=resolved_spec.model_dump(),
                    plotly_figure=fig,
                    kpi_value=scalar_val if isinstance(scalar_val, (str, int, float)) else None,
                    insight_summary=sql_out.sql_reasoning,
                    result_columns=columns,
                    result_rows=rows[:500],
                    row_count=len(rows),
                    retry_count=retry_count,
                    error=None,
                )

            # Chart widget: LLM receives only column metadata and first 5 preview rows.
            viz_prompt = (
                f"## Widget Title\n{widget_plan.title}\n\n"
                f"## Analytical Goal\n{widget_plan.analytical_goal}\n\n"
                f"## Preferred Chart Type\n{widget_plan.preferred_chart_type}\n\n"
                f"## Executed SQL\n{effective_sql}\n\n"
                f"## Result Columns\n{json.dumps(columns)}\n\n"
                f"## Total Row Count\n{len(rows)}\n\n"
                f"## First 5 Rows Preview\n{json.dumps(rows[:5], default=str)}"
            )
            spec: ChartSpec = viz_llm.invoke(
                [
                    SystemMessage(content=VIZ_GENERATOR_SYSTEM_PROMPT),
                    HumanMessage(content=viz_prompt),
                ]
            )
            fig, resolved_spec = build_plotly_figure(spec, columns, rows)
            return DashboardWidget(
                id=widget_plan.id,
                title=resolved_spec.title or widget_plan.title,
                kind="chart",
                col_span=widget_plan.col_span if widget_plan.col_span in {6, 12} else 6,
                base_sql=base_sql,
                effective_sql=effective_sql,
                bound_tables=bound_tables,
                chart_spec=resolved_spec.model_dump(),
                plotly_figure=fig,
                insight_summary=resolved_spec.insight_summary,
                result_columns=columns,
                result_rows=rows[:500],
                row_count=len(rows),
                retry_count=retry_count,
                error=None,
            )
        except Exception as exc:
            last_sql = effective_sql or candidate_sql or last_sql
            last_error = str(exc)
            retry_count += 1

    return DashboardWidget(
        id=widget_plan.id,
        title=widget_plan.title,
        kind=widget_plan.kind,
        col_span=widget_plan.col_span,
        base_sql=last_sql,
        effective_sql=last_sql,
        bound_tables=extract_bound_tables(last_sql or ""),
        retry_count=retry_count,
        error=last_error or "Widget generation failed.",
    )


def plan_dashboard(state: DashboardGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Generate a cohesive multi-widget dashboard blueprint (KPIs + charts)."""
    llm = _get_llm(config)
    structured_llm = llm.with_structured_output(DashboardPlanOutput)

    persona = state.get("persona", "executive")
    user_prompt = (state.get("user_prompt") or "").strip()
    goal_line = (
        f"User Goal: {user_prompt}"
        if user_prompt
        else f"Auto-generate a comprehensive {persona}-focused dashboard from this schema."
    )

    plan: DashboardPlanOutput = structured_llm.invoke(
        [
            SystemMessage(content=_PLANNER_SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    f"## Persona\n{persona}\n\n"
                    f"## Request\n{goal_line}\n\n"
                    f"## Database Schema\n{state['database_profile']}"
                )
            ),
        ]
    )

    seen_ids: set[str] = set()
    normalized_specs: list[dict[str, Any]] = []
    for idx, wp in enumerate(plan.planned_widgets):
        wid = wp.id.strip() or f"widget_{idx + 1}"
        if wid in seen_ids:
            wid = f"{wid}_{idx + 1}"
        seen_ids.add(wid)
        dumped = wp.model_copy(update={"id": wid}).model_dump()
        normalized_specs.append(dumped)

    return {
        "dashboard_title": plan.title,
        "dashboard_description": plan.description,
        "widget_specs": normalized_specs,
    }


def fan_out_widgets(state: DashboardGraphState) -> list[Send]:
    """Dispatch parallel Send tasks for every planned widget."""
    return [
        Send(
            "build_widget_worker",
            WidgetWorkerInput(
                widget_plan=wp,
                database_profile=state["database_profile"],
                persona=state.get("persona", "executive"),
                user_prompt=state.get("user_prompt", ""),
            ),
        )
        for wp in state.get("widget_specs", [])
    ]


def build_widget_worker(state: WidgetWorkerInput, config: RunnableConfig) -> dict[str, Any]:
    """Parallel worker node building one KPI or chart widget."""
    configurable = config.get("configurable", {})
    conn: duckdb.DuckDBPyConnection = configurable["db_conn"]
    lock: threading.RLock = configurable.get("session_lock") or threading.RLock()
    llm = _get_llm(config)

    widget_plan = PlannedWidgetSpec.model_validate(state["widget_plan"])
    widget = build_single_widget(
        widget_plan=widget_plan,
        database_profile=state["database_profile"],
        llm=llm,
        conn=conn,
        lock=lock,
        max_retries=int(configurable.get("max_retries", settings.max_agent_retries)),
        default_limit=int(configurable.get("default_limit", settings.sql_default_limit)),
        timeout_seconds=int(configurable.get("timeout_seconds", settings.sql_query_timeout_seconds)),
    )
    return {"widgets": [widget.model_dump()]}


def assemble_dashboard(state: DashboardGraphState, config: RunnableConfig) -> dict[str, Any]:
    """Order parallel widget outputs, normalize grid spans, and infer global filters."""
    configurable = config.get("configurable", {})
    conn: duckdb.DuckDBPyConnection | None = configurable.get("db_conn")
    lock: threading.RLock = configurable.get("session_lock") or threading.RLock()
    profile_obj: DatabaseProfile | None = configurable.get("database_profile")

    order_map = {wp["id"]: idx for idx, wp in enumerate(state.get("widget_specs", []))}
    built = [DashboardWidget.model_validate(w) for w in state.get("widgets", [])]
    built.sort(key=lambda w: order_map.get(w.id, 9999))

    # Normalize responsive 12-col spans: KPIs=4, charts=6 (last odd chart=12).
    chart_indices = [i for i, w in enumerate(built) if w.kind == "chart"]
    normalized_widgets: list[DashboardWidget] = []
    for i, w in enumerate(built):
        if w.kind == "kpi":
            span: Literal[3, 4, 6, 12] = 4
        elif len(chart_indices) % 2 == 1 and i == chart_indices[-1]:
            span = 12
        else:
            span = 6
        normalized_widgets.append(w.model_copy(update={"col_span": span}))

    filters: list[FilterDefinition] = []
    if profile_obj is not None:
        with lock:
            filters = infer_global_filters(profile_obj, conn=conn, max_filters=4)

    manifest = DashboardManifest(
        dashboard_id=uuid.uuid4().hex[:12],
        title=state.get("dashboard_title") or "Analytics Dashboard",
        description=state.get("dashboard_description") or "",
        persona=state.get("persona", "executive"),
        filters=filters,
        active_filters=[],
        widgets=normalized_widgets,
    )
    return {"manifest": manifest.model_dump()}


def compile_dashboard_graph() -> Any:
    """Compile the parallel LangGraph dashboard generation workflow."""
    builder = StateGraph(DashboardGraphState)
    builder.add_node("plan_dashboard", plan_dashboard)
    builder.add_node("build_widget_worker", build_widget_worker)
    builder.add_node("assemble_dashboard", assemble_dashboard)

    builder.add_edge(START, "plan_dashboard")
    builder.add_conditional_edges("plan_dashboard", fan_out_widgets, ["build_widget_worker"])
    builder.add_edge("build_widget_worker", "assemble_dashboard")
    builder.add_edge("assemble_dashboard", END)

    return builder.compile()


def classify_dashboard_edit(
    instruction: str,
    manifest: DashboardManifest,
    profile: DatabaseProfile,
    llm: BaseChatModel,
    semantic_notes: dict[str, SemanticNote] | None = None,
) -> DashboardPatchOp:
    """Route a conversational dashboard edit into a surgical DashboardPatchOp."""
    router_llm = llm.with_structured_output(DashboardPatchOp)
    widget_summary = [
        {"id": w.id, "title": w.title, "kind": w.kind, "sql": w.base_sql}
        for w in manifest.widgets
    ]
    filter_summary = [f"{f.table}.{f.column} ({f.filter_type})" for f in manifest.filters]

    prompt = (
        f"## Current Dashboard\nTitle: {manifest.title}\n"
        f"Widgets: {json.dumps(widget_summary)}\n"
        f"Filters: {json.dumps(filter_summary)}\n\n"
        f"## Available Schema\n{profile.to_prompt_context(semantic_notes=semantic_notes)}\n\n"
        f"## User Edit Instruction\n{instruction}"
    )
    return router_llm.invoke(
        [
            SystemMessage(content=_PATCH_ROUTER_SYSTEM_PROMPT),
            HumanMessage(content=prompt),
        ]
    )


def apply_dashboard_patch(
    patch: DashboardPatchOp,
    manifest: DashboardManifest,
    profile: DatabaseProfile,
    conn: duckdb.DuckDBPyConnection,
    lock: threading.RLock,
    llm: BaseChatModel,
    max_retries: int = 3,
    default_limit: int = 5000,
    timeout_seconds: int = 10,
    semantic_notes: dict[str, SemanticNote] | None = None,
) -> DashboardManifest:
    """Apply a surgical DashboardPatchOp while preserving untouched widgets identically."""
    schema_context = profile.to_prompt_context(semantic_notes=semantic_notes)
    schema_columns = {
        t.name.lower(): {c.name.lower() for c in t.columns}
        for t in profile.tables
    }

    if patch.action == "remove_widget":
        remaining = [w for w in manifest.widgets if w.id != patch.target_widget_id]
        return manifest.model_copy(update={"widgets": remaining})

    if patch.action == "add_filter":
        col_target = (patch.filter_column or "").strip().lower()
        # Support "table.column" or "column"
        tbl_hint = None
        if "." in col_target:
            tbl_hint, col_target = col_target.split(".", 1)
        with lock:
            all_candidates = infer_global_filters(profile, conn=conn, max_filters=25)
        matched = next(
            (
                f
                for f in all_candidates
                if f.column.lower() == col_target
                and (tbl_hint is None or f.table.lower() == tbl_hint)
            ),
            None,
        )
        if matched is None:
            # Build explicit categorical/date/numeric FilterDefinition if column exists in profile.
            for tbl in profile.tables:
                if tbl_hint and tbl.name.lower() != tbl_hint:
                    continue
                for col in tbl.columns:
                    if col.name.lower() == col_target:
                        ftype: Literal["date_range", "categorical", "numeric_range"] = (
                            "date_range"
                            if col.data_type.upper().startswith(("DATE", "TIMESTAMP"))
                            else ("numeric_range" if col.data_type.upper().startswith(("INT", "BIGINT", "DOUBLE", "FLOAT", "DECIMAL")) else "categorical")
                        )
                        matched = FilterDefinition(
                            id=f"{tbl.name}.{col.name}",
                            table=tbl.name,
                            column=col.name,
                            filter_type=ftype,
                            label=col.name.replace("_", " ").title(),
                            options=list(col.sample_values) if ftype == "categorical" else [],
                            min_val=col.min_value,
                            max_val=col.max_value,
                        )
                        break
                if matched:
                    break
        if matched is None:
            raise ValueError(f"Filter column '{patch.filter_column}' not found in schema.")
        existing_ids = {f.id for f in manifest.filters}
        next_filters = (
            manifest.filters if matched.id in existing_ids else [*manifest.filters, matched]
        )
        return manifest.model_copy(update={"filters": next_filters})

    if patch.action == "modify_widget":
        target = next((w for w in manifest.widgets if w.id == patch.target_widget_id), None)
        if target is None:
            raise ValueError(f"Target widget '{patch.target_widget_id}' not found.")
        plan = PlannedWidgetSpec(
            id=target.id,
            title=target.title,
            kind=target.kind,
            analytical_goal=patch.instruction,
            preferred_chart_type=(target.chart_spec or {}).get("chart_type", "bar"),
            col_span=target.col_span,
        )
        updated_widget = build_single_widget(
            widget_plan=plan,
            database_profile=schema_context,
            llm=llm,
            conn=conn,
            lock=lock,
            max_retries=max_retries,
            default_limit=default_limit,
            timeout_seconds=timeout_seconds,
            prior_sql=target.base_sql,
            active_filters=manifest.active_filters,
            schema_columns=schema_columns,
        )
        new_widgets = [
            updated_widget if w.id == target.id else w
            for w in manifest.widgets
        ]
        return manifest.model_copy(update={"widgets": new_widgets})

    if patch.action == "add_widget":
        is_kpi = "kpi" in patch.instruction.lower() or "metric card" in patch.instruction.lower()
        new_id = f"widget_{uuid.uuid4().hex[:6]}"
        plan = PlannedWidgetSpec(
            id=new_id,
            title=patch.instruction[:60].strip().rstrip("."),
            kind="kpi" if is_kpi else "chart",
            analytical_goal=patch.instruction,
            preferred_chart_type="kpi" if is_kpi else "bar",
            col_span=4 if is_kpi else 6,
        )
        new_widget = build_single_widget(
            widget_plan=plan,
            database_profile=schema_context,
            llm=llm,
            conn=conn,
            lock=lock,
            max_retries=max_retries,
            default_limit=default_limit,
            timeout_seconds=timeout_seconds,
            active_filters=manifest.active_filters,
            schema_columns=schema_columns,
        )
        return manifest.model_copy(update={"widgets": [*manifest.widgets, new_widget]})

    # regenerate_all
    graph = compile_dashboard_graph()
    res = graph.invoke(
        {
            "session_id": "regen",
            "user_prompt": patch.instruction,
            "persona": manifest.persona,
            "database_profile": schema_context,
            "dashboard_title": "",
            "dashboard_description": "",
            "widget_specs": [],
            "widgets": [],
            "manifest": None,
        },
        config={
            "configurable": {
                "llm": llm,
                "db_conn": conn,
                "session_lock": lock,
                "database_profile": profile,
                "max_retries": max_retries,
                "default_limit": default_limit,
                "timeout_seconds": timeout_seconds,
            }
        },
    )
    return DashboardManifest.model_validate(res["manifest"])
