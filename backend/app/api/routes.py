"""FastAPI routes for dataset ingestion, session management, SSE streaming, and CSV export."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import queue
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import duckdb
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.chart_builder import build_plotly_figure
from app.agent.graph import compile_agent_graph
from app.agent.state import ChartSpec, create_initial_state
from app.api.dashboard_routes import dashboard_router
from app.api.rate_limit import enforce_llm_rate_limit, resolve_api_key_override
from app.config import settings
from app.data.ingestor import ingest_file, ingest_postgres, ingest_sqlite
from app.data.profiler import profile_database
from app.data.schemas import DatabaseProfile
from app.data.session_store import SessionNotFoundError, session_store
from app.data.suggestions import generate_suggested_prompts

router = APIRouter(prefix="/api", tags=["querylens"])

_SAMPLE_FILES = {
    "sales": "messy_sales.xlsx",
    "messy_sales": "messy_sales.xlsx",
    "ecommerce": "ecommerce.sqlite",
    "enterprise_saas": "enterprise_saas.sqlite",
    "saas": "enterprise_saas.sqlite",
}

_NODE_LABELS = {
    "route_intent": "Classifying intent",
    "prune_schema": "Profiling relevant schema",
    "generate_sql": "Generating DuckDB SQL",
    "validate_sql": "Validating SQL AST",
    "execute_sql": "Executing query",
    "generate_chart_spec": "Designing visualization",
    "build_chart": "Binding chart data",
}


class SessionResponse(BaseModel):
    """Response returned when a dataset session is created or fetched."""

    session_id: str
    profile: DatabaseProfile
    suggested_prompts: list[str] = Field(default_factory=list)


class ConnectRequest(BaseModel):
    """Request body for connecting a read-only SQLite or PostgreSQL URI."""

    uri: str = Field(..., min_length=1)
    db_schema: str = Field(default="public", alias="schema")


class QueryStreamRequest(BaseModel):
    """Request body for streaming an analytics query over SSE."""

    session_id: str
    prompt: str


class RechartRequest(BaseModel):
    """Request body for switching chart type on the latest query result."""

    chart_spec: ChartSpec


def _build_suggested_prompts(profile: DatabaseProfile, sample_name: str | None = None) -> list[str]:
    return generate_suggested_prompts(profile)


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


def _get_graph(request: Request) -> Any:
    graph = getattr(request.app.state, "agent_graph", None)
    if graph is None:
        graph = compile_agent_graph(include_viz=True)
        request.app.state.agent_graph = graph
    return graph


def _get_llm_override(request: Request) -> Any:
    return getattr(request.app.state, "llm_override", None)


@router.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/sessions/{session_id}", response_model=SessionResponse)
def get_session_info(session_id: str) -> SessionResponse:
    try:
        sess = session_store.get_session(session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return SessionResponse(
        session_id=sess.session_id,
        profile=sess.profile,
        suggested_prompts=_build_suggested_prompts(sess.profile),
    )


@router.post("/sessions/upload", response_model=SessionResponse)
async def upload_dataset(file: UploadFile = File(...)) -> SessionResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Uploaded file must have a filename.")

    suffix = Path(file.filename).suffix.lower()
    if suffix not in {".xlsx", ".xlsm", ".csv", ".sqlite", ".sqlite3", ".db"}:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file extension '{suffix}'. Allowed: .xlsx, .csv, .sqlite, .db",
        )

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    temp_dir = Path(tempfile.mkdtemp(prefix="querylens_upload_"))
    target_path = temp_dir / Path(file.filename).name

    total_bytes = 0
    try:
        with target_path.open("wb") as out_f:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds maximum allowed size of {settings.max_upload_size_mb} MB.",
                    )
                out_f.write(chunk)

        conn = duckdb.connect(":memory:")
        try:
            ingestion = ingest_file(conn, target_path)
            profile = profile_database(conn, ingestion)
        except Exception as exc:
            conn.close()
            raise HTTPException(status_code=400, detail=f"Failed to ingest file: {exc}") from exc

        sess = session_store.create_session(conn=conn, profile=profile, temp_dir=temp_dir)
        return SessionResponse(
            session_id=sess.session_id,
            profile=profile,
            suggested_prompts=_build_suggested_prompts(profile),
        )
    except HTTPException:
        if temp_dir.exists():
            import shutil

            shutil.rmtree(temp_dir, ignore_errors=True)
        raise


@router.post("/sessions/sample/{sample_name}", response_model=SessionResponse)
def load_sample_dataset(sample_name: str) -> SessionResponse:
    key = sample_name.lower().strip()
    filename = _SAMPLE_FILES.get(key)
    if filename is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown sample '{sample_name}'. Available: {sorted(_SAMPLE_FILES.keys())}",
        )

    sample_path = settings.resolved_sample_data_dir / filename
    if not sample_path.exists():
        raise HTTPException(status_code=404, detail=f"Sample dataset file not found: {sample_path}")

    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_file(conn, sample_path)
        profile = profile_database(conn, ingestion)
    except Exception as exc:
        conn.close()
        raise HTTPException(status_code=500, detail=f"Failed to load sample dataset: {exc}") from exc

    sess = session_store.create_session(conn=conn, profile=profile)
    return SessionResponse(
        session_id=sess.session_id,
        profile=profile,
        suggested_prompts=_build_suggested_prompts(profile, sample_name=key),
    )


@router.post("/sessions/connect", response_model=SessionResponse)
def connect_database(payload: ConnectRequest) -> SessionResponse:
    uri = payload.uri.strip()
    parsed = urlparse(uri)

    conn = duckdb.connect(":memory:")
    try:
        if parsed.scheme in {"postgresql", "postgres", "postgresql+psycopg", "postgresql+psycopg2"}:
            ingestion = ingest_postgres(conn, uri=uri, schema=payload.db_schema)
        elif parsed.scheme == "sqlite":
            # Support sqlite:///abs/path or sqlite://relative/path
            raw_path = unquote(parsed.path)
            if uri.startswith("sqlite:///") and not uri.startswith("sqlite:////"):
                # Keep leading slash for absolute path (sqlite:///Users/... -> /Users/...)
                sqlite_path = Path(raw_path)
            else:
                sqlite_path = Path(f"{parsed.netloc}{raw_path}")
            ingestion = ingest_sqlite(conn, sqlite_path)
        elif not parsed.scheme and Path(uri).suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
            ingestion = ingest_sqlite(conn, Path(uri))
        else:
            raise ValueError(
                "Unsupported URI. Use 'sqlite:///path/to/db.sqlite' or 'postgresql://user:pass@host:5432/db'."
            )
        profile = profile_database(conn, ingestion)
    except FileNotFoundError as exc:
        conn.close()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        conn.close()
        raise HTTPException(status_code=400, detail=f"Failed to connect to database: {exc}") from exc

    sess = session_store.create_session(conn=conn, profile=profile)
    return SessionResponse(
        session_id=sess.session_id,
        profile=profile,
        suggested_prompts=_build_suggested_prompts(profile),
    )


@router.post("/query/stream")
async def stream_query(payload: QueryStreamRequest, request: Request) -> StreamingResponse:
    api_key_override = resolve_api_key_override(request)
    enforce_llm_rate_limit(request, api_key_override=api_key_override)

    try:
        sess = session_store.get_session(payload.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    graph = _get_graph(request)
    llm_override = _get_llm_override(request)
    event_queue: queue.Queue[str | None] = queue.Queue()

    def _next_expected_node(node_name: str, accumulated: dict[str, Any]) -> str | None:
        if node_name == "route_intent":
            return "prune_schema" if accumulated.get("intent") == "analytics" else None
        if node_name == "prune_schema":
            return "generate_sql"
        if node_name == "generate_sql":
            return "validate_sql"
        if node_name == "validate_sql":
            if accumulated.get("validation_error") is None:
                return "execute_sql"
            if accumulated.get("retry_count", 0) < settings.max_agent_retries:
                return "generate_sql"
            return None
        if node_name == "execute_sql":
            if accumulated.get("execution_error") is None:
                return "generate_chart_spec"
            if accumulated.get("retry_count", 0) < settings.max_agent_retries:
                return "generate_sql"
            return None
        if node_name == "generate_chart_spec":
            return "build_chart"
        return None

    def _run_graph_worker() -> None:
        with sess.lock:
            init_state = create_initial_state(
                session_id=sess.session_id,
                user_prompt=payload.prompt,
                database_profile=sess.profile.to_prompt_context(),
                chat_history=list(sess.chat_history),
            )
            accumulated: dict[str, Any] = dict(init_state)

            configurable: dict[str, Any] = {
                "db_conn": sess.conn,
                "database_profile": sess.profile,
                "max_retries": settings.max_agent_retries,
                "default_limit": settings.sql_default_limit,
                "timeout_seconds": settings.sql_query_timeout_seconds,
                "api_key_override": api_key_override,
            }
            if llm_override is not None:
                configurable["llm"] = llm_override

            event_queue.put(
                _format_sse(
                    "node_start",
                    {"node": "route_intent", "label": _NODE_LABELS["route_intent"]},
                )
            )

            try:
                for update in graph.stream(
                    init_state,
                    config={"configurable": configurable},
                    stream_mode="updates",
                ):
                    for node_name, delta in update.items():
                        if isinstance(delta, dict):
                            accumulated.update(delta)

                        if node_name == "generate_sql":
                            event_queue.put(
                                _format_sse(
                                    "sql_generated",
                                    {
                                        "sql_query": accumulated.get("sql_query"),
                                        "sql_reasoning": accumulated.get("sql_reasoning"),
                                        "attempt": accumulated.get("retry_count", 0) + 1,
                                    },
                                )
                            )
                        elif node_name == "validate_sql" and accumulated.get("validation_error"):
                            event_queue.put(
                                _format_sse(
                                    "retry_triggered",
                                    {
                                        "stage": "validation",
                                        "attempt": accumulated.get("retry_count", 0),
                                        "error": accumulated.get("validation_error"),
                                        "failed_sql": accumulated.get("sql_query"),
                                    },
                                )
                            )
                        elif node_name == "execute_sql" and accumulated.get("execution_error"):
                            event_queue.put(
                                _format_sse(
                                    "retry_triggered",
                                    {
                                        "stage": "execution",
                                        "attempt": accumulated.get("retry_count", 0),
                                        "error": accumulated.get("execution_error"),
                                        "failed_sql": accumulated.get("sql_query"),
                                    },
                                )
                            )

                        next_node = _next_expected_node(node_name, accumulated)
                        if next_node:
                            event_queue.put(
                                _format_sse(
                                    "node_start",
                                    {
                                        "node": next_node,
                                        "label": _NODE_LABELS.get(next_node, next_node),
                                    },
                                )
                            )

                terminal_err = accumulated.get("validation_error") or accumulated.get("execution_error")
                if terminal_err:
                    event_queue.put(
                        _format_sse(
                            "error",
                            {
                                "message": terminal_err,
                                "sql_query": accumulated.get("sql_query"),
                                "retry_count": accumulated.get("retry_count", 0),
                                "retry_history": accumulated.get("retry_history", []),
                            },
                        )
                    )
                    return

                intent = accumulated.get("intent", "analytics")
                if intent in {"clarify", "out_of_scope"}:
                    event_queue.put(
                        _format_sse(
                            "result_ready",
                            {
                                "intent": intent,
                                "clarification_message": accumulated.get("clarification_message"),
                                "sql_query": None,
                                "sql_reasoning": None,
                                "chart_spec": None,
                                "plotly_figure": None,
                                "insight_summary": accumulated.get("clarification_message"),
                                "result_columns": [],
                                "result_rows": [],
                                "row_count": 0,
                                "retry_count": 0,
                                "retry_history": [],
                                "execution_time_ms": None,
                            },
                        )
                    )
                    return

                full_columns = accumulated.get("result_columns", [])
                full_rows = accumulated.get("result_rows", [])
                session_store.record_turn(
                    session_id=sess.session_id,
                    user_prompt=payload.prompt,
                    sql_query=accumulated.get("sql_query"),
                    chart_spec=accumulated.get("chart_spec"),
                    result_columns=full_columns,
                    result_rows=full_rows,
                )

                event_queue.put(
                    _format_sse(
                        "result_ready",
                        {
                            "intent": intent,
                            "clarification_message": None,
                            "sql_query": accumulated.get("sql_query"),
                            "sql_reasoning": accumulated.get("sql_reasoning"),
                            "chart_spec": accumulated.get("chart_spec"),
                            "plotly_figure": accumulated.get("plotly_figure"),
                            "insight_summary": accumulated.get("insight_summary"),
                            "result_columns": full_columns,
                            "result_rows": full_rows[:500],
                            "row_count": accumulated.get("row_count", len(full_rows)),
                            "retry_count": accumulated.get("retry_count", 0),
                            "retry_history": accumulated.get("retry_history", []),
                            "execution_time_ms": accumulated.get("execution_time_ms"),
                        },
                    )
                )
            except Exception as exc:
                event_queue.put(
                    _format_sse(
                        "error",
                        {
                            "message": f"Agent execution failed: {exc}",
                            "sql_query": accumulated.get("sql_query"),
                            "retry_count": accumulated.get("retry_count", 0),
                            "retry_history": accumulated.get("retry_history", []),
                        },
                    )
                )
            finally:
                event_queue.put(None)

    worker = threading.Thread(target=_run_graph_worker, daemon=True)
    worker.start()

    async def _event_generator():
        while True:
            item = await asyncio.to_thread(event_queue.get)
            if item is None:
                break
            yield item

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/rechart")
def rechart_latest_result(session_id: str, payload: RechartRequest) -> dict[str, Any]:
    """Rebuild Plotly JSON for the latest query result using a user-selected ChartSpec."""
    try:
        sess = session_store.get_session(session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with sess.lock:
        if not sess.latest_result_columns:
            raise HTTPException(status_code=400, detail="No query result available to rechart.")
        figure, resolved = build_plotly_figure(
            spec=payload.chart_spec,
            result_columns=sess.latest_result_columns,
            result_rows=sess.latest_result_rows,
        )
    return {
        "chart_spec": resolved.model_dump(),
        "plotly_figure": figure,
    }


@router.get("/sessions/{session_id}/export.csv")
def export_latest_csv(session_id: str) -> StreamingResponse:
    """Download the latest query result set for a session as a CSV attachment."""
    try:
        sess = session_store.get_session(session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with sess.lock:
        columns = list(sess.latest_result_columns)
        rows = list(sess.latest_result_rows)

    if not columns:
        raise HTTPException(status_code=404, detail="No query results available to export.")

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    buffer.seek(0)

    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="querylens_{session_id}.csv"',
        },
    )


router.include_router(dashboard_router)
