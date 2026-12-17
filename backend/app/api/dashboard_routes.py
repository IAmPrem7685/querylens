"""V2 Dashboard Studio API routes: parallel generation, zero-LLM filtering, surgical edits, and bridges."""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.chart_builder import build_plotly_figure
from app.agent.dashboard_graph import (
    apply_dashboard_patch,
    classify_dashboard_edit,
    compile_dashboard_graph,
)
from app.agent.guardrails import validate_and_sanitize_sql
from app.agent.llm import get_chat_model
from app.agent.state import ChartSpec
from app.api.rate_limit import enforce_llm_rate_limit, resolve_api_key_override
from app.config import settings
from app.dashboard.driver_analysis import explain_spike
from app.dashboard.filter_engine import (
    apply_filters_to_sql,
    extract_bound_tables,
    infer_global_filters,
    refresh_dashboard_widgets,
)
from app.dashboard.schemas import (
    ActiveFilter,
    DashboardManifest,
    DashboardWidget,
    SpikeExplanation,
)
from app.data.session_store import SessionNotFoundError, session_store

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DashboardGenerateRequest(BaseModel):
    session_id: str
    prompt: str = Field(..., min_length=1)
    persona: Literal["executive", "product", "operations"] = "executive"


class DashboardAutoRequest(BaseModel):
    session_id: str
    persona: Literal["executive", "product", "operations"] = "executive"


class DashboardEditRequest(BaseModel):
    session_id: str
    instruction: str = Field(..., min_length=1)


class DashboardFilterRequest(BaseModel):
    session_id: str
    active_filters: list[ActiveFilter] = Field(default_factory=list)


class DashboardPinRequest(BaseModel):
    session_id: str
    title: str | None = None
    sql_query: str
    chart_spec: dict[str, Any]
    plotly_figure: dict[str, Any] | None = None
    insight_summary: str | None = None
    result_columns: list[str] = Field(default_factory=list)
    result_rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0


class ExplainPointRequest(BaseModel):
    session_id: str
    widget_id: str
    selected_x: str
    x_column: str | None = None
    metric_column: str | None = None


class DeepDiveRequest(BaseModel):
    session_id: str
    widget_id: str


class WidgetRechartRequest(BaseModel):
    session_id: str
    widget_id: str
    chart_type: Literal["bar", "line", "scatter", "pie", "histogram", "heatmap", "kpi", "table"]


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


def _get_dashboard_graph(request: Request) -> Any:
    graph = getattr(request.app.state, "dashboard_graph", None)
    if graph is None:
        graph = compile_dashboard_graph()
        request.app.state.dashboard_graph = graph
    return graph


def _resolve_llm(request: Request, api_key_override: str | None) -> Any:
    override = getattr(request.app.state, "llm_override", None)
    if override is not None:
        return override
    return get_chat_model(settings, api_key_override=api_key_override)


def _stream_dashboard_generation(
    request: Request,
    session_id: str,
    prompt: str,
    persona: str,
) -> StreamingResponse:
    api_key_override = resolve_api_key_override(request)
    enforce_llm_rate_limit(request, api_key_override=api_key_override)

    try:
        sess = session_store.get_session(session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    graph = _get_dashboard_graph(request)
    llm_override = getattr(request.app.state, "llm_override", None)
    event_queue: queue.Queue[str | None] = queue.Queue()

    def _worker() -> None:
        init_state = {
            "session_id": sess.session_id,
            "user_prompt": prompt,
            "persona": persona,
            "database_profile": sess.get_prompt_context(),
            "dashboard_title": "",
            "dashboard_description": "",
            "widget_specs": [],
            "widgets": [],
            "manifest": None,
        }
        configurable: dict[str, Any] = {
            "db_conn": sess.conn,
            "session_lock": sess.lock,
            "database_profile": sess.profile,
            "max_retries": settings.max_agent_retries,
            "default_limit": settings.sql_default_limit,
            "timeout_seconds": settings.sql_query_timeout_seconds,
            "api_key_override": api_key_override,
        }
        if llm_override is not None:
            configurable["llm"] = llm_override

        try:
            final_manifest: dict[str, Any] | None = None
            for update in graph.stream(
                init_state,
                config={"configurable": configurable},
                stream_mode="updates",
            ):
                for node_name, delta in update.items():
                    if not isinstance(delta, dict):
                        continue
                    if node_name == "plan_dashboard":
                        specs = delta.get("widget_specs", [])
                        event_queue.put(
                            _format_sse(
                                "plan_ready",
                                {
                                    "title": delta.get("dashboard_title"),
                                    "description": delta.get("dashboard_description"),
                                    "planned_widgets": specs,
                                },
                            )
                        )
                        for wp in specs:
                            event_queue.put(
                                _format_sse(
                                    "widget_started",
                                    {
                                        "id": wp["id"],
                                        "title": wp["title"],
                                        "kind": wp["kind"],
                                        "col_span": wp.get("col_span", 6),
                                    },
                                )
                            )
                    elif node_name == "build_widget_worker":
                        for w_dict in delta.get("widgets", []):
                            if w_dict.get("error"):
                                event_queue.put(
                                    _format_sse(
                                        "widget_failed",
                                        {
                                            "id": w_dict["id"],
                                            "title": w_dict["title"],
                                            "error": w_dict["error"],
                                            "retry_count": w_dict.get("retry_count", 0),
                                        },
                                    )
                                )
                            else:
                                event_queue.put(_format_sse("widget_ready", w_dict))
                    elif node_name == "assemble_dashboard":
                        final_manifest = delta.get("manifest")

            if final_manifest is None:
                event_queue.put(_format_sse("error", {"message": "Dashboard assembly produced no manifest."}))
                return

            manifest_obj = DashboardManifest.model_validate(final_manifest)
            with sess.lock:
                sess.active_dashboard = manifest_obj
            event_queue.put(_format_sse("dashboard_ready", manifest_obj.model_dump()))
        except Exception as exc:
            event_queue.put(_format_sse("error", {"message": f"Dashboard generation failed: {exc}"}))
        finally:
            event_queue.put(None)

    threading.Thread(target=_worker, daemon=True).start()

    async def _gen():
        while True:
            item = await asyncio.to_thread(event_queue.get)
            if item is None:
                break
            yield item

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@dashboard_router.get("/{session_id}")
def get_active_dashboard(session_id: str) -> dict[str, Any]:
    try:
        sess = session_store.get_session(session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "manifest": sess.active_dashboard.model_dump() if sess.active_dashboard else None,
    }


@dashboard_router.post("/generate/stream")
async def generate_dashboard_stream(payload: DashboardGenerateRequest, request: Request) -> StreamingResponse:
    return _stream_dashboard_generation(
        request=request,
        session_id=payload.session_id,
        prompt=payload.prompt,
        persona=payload.persona,
    )


@dashboard_router.post("/auto/stream")
async def auto_dashboard_stream(payload: DashboardAutoRequest, request: Request) -> StreamingResponse:
    return _stream_dashboard_generation(
        request=request,
        session_id=payload.session_id,
        prompt="",
        persona=payload.persona,
    )


@dashboard_router.post("/edit/stream")
async def edit_dashboard_stream(payload: DashboardEditRequest, request: Request) -> StreamingResponse:
    api_key_override = resolve_api_key_override(request)
    enforce_llm_rate_limit(request, api_key_override=api_key_override)

    try:
        sess = session_store.get_session(payload.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if sess.active_dashboard is None:
        raise HTTPException(status_code=400, detail="No active dashboard in this session to edit.")

    event_queue: queue.Queue[str | None] = queue.Queue()

    def _worker() -> None:
        try:
            llm = _resolve_llm(request, api_key_override)
            with sess.lock:
                current_manifest = sess.active_dashboard
                notes_snapshot = dict(sess.semantic_notes)
            assert current_manifest is not None

            patch = classify_dashboard_edit(
                instruction=payload.instruction,
                manifest=current_manifest,
                profile=sess.profile,
                llm=llm,
                semantic_notes=notes_snapshot or None,
            )
            event_queue.put(_format_sse("patch_classified", patch.model_dump()))

            if patch.action in {"add_widget", "modify_widget"}:
                event_queue.put(
                    _format_sse(
                        "widget_started",
                        {
                            "id": patch.target_widget_id or "new_widget",
                            "title": payload.instruction[:60],
                            "kind": "chart",
                            "col_span": 6,
                        },
                    )
                )

            updated_manifest = apply_dashboard_patch(
                patch=patch,
                manifest=current_manifest,
                profile=sess.profile,
                conn=sess.conn,
                lock=sess.lock,
                llm=llm,
                max_retries=settings.max_agent_retries,
                default_limit=settings.sql_default_limit,
                timeout_seconds=settings.sql_query_timeout_seconds,
                semantic_notes=notes_snapshot or None,
            )

            if patch.action == "remove_widget" and patch.target_widget_id:
                event_queue.put(
                    _format_sse("widget_removed", {"target_widget_id": patch.target_widget_id})
                )
            elif patch.action == "add_filter":
                event_queue.put(
                    _format_sse(
                        "filter_added",
                        {"filters": [f.model_dump() for f in updated_manifest.filters]},
                    )
                )
            elif patch.action in {"add_widget", "modify_widget"} and updated_manifest.widgets:
                target_w = (
                    next(
                        (w for w in updated_manifest.widgets if w.id == patch.target_widget_id),
                        updated_manifest.widgets[-1],
                    )
                    if patch.action == "modify_widget"
                    else updated_manifest.widgets[-1]
                )
                if target_w.error:
                    event_queue.put(
                        _format_sse(
                            "widget_failed",
                            {
                                "id": target_w.id,
                                "title": target_w.title,
                                "error": target_w.error,
                                "retry_count": target_w.retry_count,
                            },
                        )
                    )
                else:
                    event_queue.put(_format_sse("widget_ready", target_w.model_dump()))

            with sess.lock:
                sess.active_dashboard = updated_manifest

            event_queue.put(_format_sse("dashboard_ready", updated_manifest.model_dump()))
        except Exception as exc:
            event_queue.put(_format_sse("error", {"message": f"Dashboard edit failed: {exc}"}))
        finally:
            event_queue.put(None)

    threading.Thread(target=_worker, daemon=True).start()

    async def _gen():
        while True:
            item = await asyncio.to_thread(event_queue.get)
            if item is None:
                break
            yield item

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@dashboard_router.post("/filter")
def filter_dashboard(payload: DashboardFilterRequest) -> dict[str, Any]:
    """Zero-LLM deterministic SQLGlot AST rewrite + DuckDB refresh."""
    try:
        sess = session_store.get_session(payload.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if sess.active_dashboard is None:
        raise HTTPException(status_code=400, detail="No active dashboard in this session to filter.")

    try:
        updated_manifest, refreshed_ids, elapsed_ms = refresh_dashboard_widgets(
            session=sess,
            manifest=sess.active_dashboard,
            active_filters=payload.active_filters,
            default_limit=settings.sql_default_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with sess.lock:
        sess.active_dashboard = updated_manifest

    return {
        "manifest": updated_manifest.model_dump(),
        "refreshed_widget_ids": refreshed_ids,
        "elapsed_ms": elapsed_ms,
        "llm_tokens": 0,
    }


@dashboard_router.post("/pin")
def pin_explorer_chart(payload: DashboardPinRequest) -> dict[str, Any]:
    """Pin an Explorer query + ChartSpec into the session's active_dashboard."""
    try:
        sess = session_store.get_session(payload.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    validation = validate_and_sanitize_sql(payload.sql_query, default_limit=settings.sql_default_limit)
    if not validation.is_valid or not validation.safe_sql:
        raise HTTPException(status_code=400, detail=f"Invalid SQL for pin: {validation.error}")

    base_sql = validation.safe_sql
    bound_tables = extract_bound_tables(base_sql)
    spec = ChartSpec.model_validate(payload.chart_spec)
    is_kpi = spec.chart_type == "kpi"

    with sess.lock:
        if sess.active_dashboard is None:
            filters = infer_global_filters(sess.profile, conn=sess.conn, max_filters=4)
            sess.active_dashboard = DashboardManifest(
                dashboard_id=uuid.uuid4().hex[:12],
                title=f"{sess.profile.source_label} Studio",
                description="Custom dashboard assembled from Explorer & Studio.",
                persona="executive",
                filters=filters,
                active_filters=[],
                widgets=[],
            )

        manifest = sess.active_dashboard
        schema_columns = {
            t.name.lower(): {c.name.lower() for c in t.columns}
            for t in sess.profile.tables
        }
        effective_sql = base_sql
        rows = list(payload.result_rows)
        cols = list(payload.result_columns)
        fig = payload.plotly_figure

        if manifest.active_filters and (set(bound_tables) & {f.table.lower() for f in manifest.active_filters}):
            effective_sql = apply_filters_to_sql(
                base_sql=base_sql,
                active_filters=manifest.active_filters,
                schema_columns=schema_columns,
                default_limit=settings.sql_default_limit,
            )
            cur = sess.conn.execute(effective_sql)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            fig, spec = build_plotly_figure(spec, cols, rows)
        elif fig is None and cols:
            fig, spec = build_plotly_figure(spec, cols, rows)

        kpi_val = rows[0].get(cols[0]) if is_kpi and rows and cols else None
        widget = DashboardWidget(
            id=f"pinned_{uuid.uuid4().hex[:6]}",
            title=payload.title or spec.title,
            kind="kpi" if is_kpi else "chart",
            col_span=4 if is_kpi else 6,
            base_sql=base_sql,
            effective_sql=effective_sql,
            bound_tables=bound_tables,
            chart_spec=spec.model_dump(),
            plotly_figure=fig,
            kpi_value=kpi_val if isinstance(kpi_val, (str, int, float)) else None,
            insight_summary=payload.insight_summary or spec.insight_summary,
            result_columns=cols,
            result_rows=rows[:500],
            row_count=payload.row_count or len(rows),
        )
        updated_manifest = manifest.model_copy(update={"widgets": [*manifest.widgets, widget]})
        sess.active_dashboard = updated_manifest

    return {
        "manifest": updated_manifest.model_dump(),
        "pinned_widget": widget.model_dump(),
    }


@dashboard_router.post("/widget/rechart")
def rechart_dashboard_widget(payload: WidgetRechartRequest) -> dict[str, Any]:
    """Zero-LLM chart-type switcher for a single dashboard card."""
    try:
        sess = session_store.get_session(payload.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with sess.lock:
        if sess.active_dashboard is None:
            raise HTTPException(status_code=404, detail="No active dashboard found.")
        target = next((w for w in sess.active_dashboard.widgets if w.id == payload.widget_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"Widget '{payload.widget_id}' not found.")
        base_spec = ChartSpec.model_validate(
            target.chart_spec
            or {
                "chart_type": payload.chart_type,
                "title": target.title,
                "y_columns": [],
                "insight_summary": target.insight_summary or "",
            }
        )
        next_spec = base_spec.model_copy(update={"chart_type": payload.chart_type})
        fig, resolved = build_plotly_figure(next_spec, target.result_columns, target.result_rows)
        updated_widget = target.model_copy(
            update={
                "chart_spec": resolved.model_dump(),
                "plotly_figure": fig,
            }
        )
        updated_widgets = [
            updated_widget if w.id == target.id else w
            for w in sess.active_dashboard.widgets
        ]
        sess.active_dashboard = sess.active_dashboard.model_copy(update={"widgets": updated_widgets})

    return {
        "widget": updated_widget.model_dump(),
        "manifest": sess.active_dashboard.model_dump(),
    }


@dashboard_router.post("/explain-point", response_model=SpikeExplanation)
def explain_dashboard_point(payload: ExplainPointRequest, request: Request) -> SpikeExplanation:
    """Compute verified DuckDB drivers for a clicked chart point and narrate concisely."""
    api_key_override = resolve_api_key_override(request)
    enforce_llm_rate_limit(request, api_key_override=api_key_override)

    try:
        sess = session_store.get_session(payload.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if sess.active_dashboard is None:
        raise HTTPException(status_code=404, detail="No active dashboard found.")

    widget = next((w for w in sess.active_dashboard.widgets if w.id == payload.widget_id), None)
    if widget is None or not widget.base_sql:
        raise HTTPException(status_code=404, detail=f"Widget '{payload.widget_id}' not found.")

    spec = widget.chart_spec or {}
    x_col = payload.x_column or spec.get("x_column") or (widget.result_columns[0] if widget.result_columns else None)
    y_cols = spec.get("y_columns") or []
    metric_col = payload.metric_column or (y_cols[0] if y_cols else (widget.result_columns[1] if len(widget.result_columns) > 1 else None))

    if not x_col or not metric_col:
        raise HTTPException(status_code=400, detail="Widget does not expose x/metric columns for explanation.")

    llm = _resolve_llm(request, api_key_override)
    target_table = widget.bound_tables[0] if widget.bound_tables else None
    try:
        return explain_spike(
            session=sess,
            base_sql=widget.base_sql,
            active_filters=sess.active_dashboard.active_filters,
            target_table=target_table,
            date_or_x_col=x_col,
            selected_x=payload.selected_x,
            metric_col=metric_col,
            llm=llm,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@dashboard_router.post("/deep-dive")
def deep_dive_in_explorer(payload: DeepDiveRequest) -> dict[str, Any]:
    """Seed Explorer with a dashboard card's current filtered SQL & chart context without mutating dashboard."""
    try:
        sess = session_store.get_session(payload.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with sess.lock:
        if sess.active_dashboard is None:
            raise HTTPException(status_code=404, detail="No active dashboard found.")
        widget = next((w for w in sess.active_dashboard.widgets if w.id == payload.widget_id), None)
        if widget is None:
            raise HTTPException(status_code=404, detail=f"Widget '{payload.widget_id}' not found.")

        sql = widget.effective_sql or widget.base_sql
        if not sql:
            raise HTTPException(status_code=400, detail="Selected widget has no SQL query to deep-dive.")

        cur = sess.conn.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]

        seed_prompt = f"Deep-dive from Dashboard: {widget.title}"
        session_store.record_turn(
            session_id=sess.session_id,
            user_prompt=seed_prompt,
            sql_query=sql,
            chart_spec=widget.chart_spec,
            result_columns=cols,
            result_rows=rows,
        )

    return {
        "prompt": seed_prompt,
        "result": {
            "intent": "analytics",
            "clarification_message": None,
            "sql_query": sql,
            "sql_reasoning": f"Imported from Dashboard card '{widget.title}' with active filters applied.",
            "chart_spec": widget.chart_spec,
            "plotly_figure": widget.plotly_figure,
            "insight_summary": widget.insight_summary,
            "result_columns": cols,
            "result_rows": rows[:500],
            "row_count": len(rows),
            "retry_count": widget.retry_count,
            "retry_history": [],
            "execution_time_ms": None,
        },
    }
