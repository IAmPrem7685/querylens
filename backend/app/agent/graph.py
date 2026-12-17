"""Compiled LangGraph StateGraph for intent routing, SQL generation, guardrails, and self-correction."""

from __future__ import annotations

import json
import math
import re
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import duckdb
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.agent.chart_builder import build_plotly_figure
from app.agent.guardrails import validate_and_sanitize_sql
from app.agent.llm import get_chat_model
from app.agent.prompts import (
    ROUTER_SYSTEM_PROMPT,
    SQL_GENERATOR_SYSTEM_PROMPT,
    VIZ_GENERATOR_SYSTEM_PROMPT,
    build_sql_user_prompt,
    format_chat_history,
)
from app.agent.state import AgentState, ChartSpec, RouterDecision, SQLGenerationOutput
from app.config import settings
from app.data.schemas import DatabaseProfile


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


def _get_llm(config: RunnableConfig) -> Any:
    configurable = config.get("configurable", {})
    llm = configurable.get("llm")
    if llm is not None:
        return llm
    return get_chat_model(settings, api_key_override=configurable.get("api_key_override"))


def _get_max_retries(config: RunnableConfig) -> int:
    configurable = config.get("configurable", {})
    return int(configurable.get("max_retries", settings.max_agent_retries))


def _get_default_limit(config: RunnableConfig) -> int:
    configurable = config.get("configurable", {})
    return int(configurable.get("default_limit", settings.sql_default_limit))


def _get_timeout_seconds(config: RunnableConfig) -> int:
    configurable = config.get("configurable", {})
    return int(configurable.get("timeout_seconds", settings.sql_query_timeout_seconds))


def route_intent(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Classify prompt intent (analytics, clarify, out_of_scope) and select candidate tables."""
    user_prompt = state["user_prompt"].strip()
    if not user_prompt:
        return {
            "intent": "clarify",
            "clarification_message": "Please enter a question about your loaded dataset.",
            "selected_tables": [],
        }

    llm: BaseChatModel = _get_llm(config)
    structured_llm = llm.with_structured_output(RouterDecision)

    router_input = (
        f"## Database Schema\n{state['database_profile']}\n\n"
        f"## Recent Conversation History\n{format_chat_history(state.get('chat_history', []))}\n\n"
        f"## User Prompt\n{user_prompt}"
    )

    decision: RouterDecision = structured_llm.invoke(
        [
            SystemMessage(content=ROUTER_SYSTEM_PROMPT),
            HumanMessage(content=router_input),
        ]
    )

    return {
        "intent": decision.intent,
        "clarification_message": decision.clarification_message,
        "selected_tables": decision.relevant_tables,
    }


def prune_schema(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Prune schema context to relevant tables while preserving follow-up table references."""
    configurable = config.get("configurable", {})
    profile_obj: DatabaseProfile | None = configurable.get("database_profile")
    if profile_obj is None:
        return {}

    available_names = [t.name for t in profile_obj.tables]
    if not available_names:
        return {}

    chosen_set: set[str] = set()
    for name in state.get("selected_tables", []):
        if name in available_names:
            chosen_set.add(name)

    # Also keep any table explicitly mentioned in the prompt or recent SQL history.
    combined_text = state["user_prompt"].lower()
    for turn in state.get("chat_history", [])[-2:]:
        if turn.get("sql_query"):
            combined_text += " " + str(turn["sql_query"]).lower()

    for table_name in available_names:
        if re.search(rf"\b{re.escape(table_name.lower())}\b", combined_text):
            chosen_set.add(table_name)

    selected = [t for t in available_names if t in chosen_set] or available_names
    sess = configurable.get("session")
    if sess is not None and hasattr(sess, "get_prompt_context"):
        prompt_ctx = sess.get_prompt_context(allowed_tables=set(selected))
    else:
        semantic_notes = configurable.get("semantic_notes")
        prompt_ctx = profile_obj.to_prompt_context(
            selected_tables=selected,
            semantic_notes=semantic_notes,
        )
    return {
        "selected_tables": selected,
        "database_profile": prompt_ctx,
    }


def generate_sql(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Generate or self-correct a DuckDB SQL query from the pruned schema and error trace."""
    llm: BaseChatModel = _get_llm(config)
    structured_llm = llm.with_structured_output(SQLGenerationOutput)

    error_trace = state.get("validation_error") or state.get("execution_error")
    failed_sql = state.get("sql_query") if error_trace else None

    user_msg = build_sql_user_prompt(
        user_prompt=state["user_prompt"],
        database_profile=state["database_profile"],
        chat_history=state.get("chat_history", []),
        failed_sql=failed_sql,
        error_trace=error_trace,
    )

    output: SQLGenerationOutput = structured_llm.invoke(
        [
            SystemMessage(content=SQL_GENERATOR_SYSTEM_PROMPT),
            HumanMessage(content=user_msg),
        ]
    )

    return {
        "sql_query": output.sql_query,
        "sql_reasoning": output.sql_reasoning,
        "validation_error": None,
        "execution_error": None,
    }


def validate_sql(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Validate SQL AST via sqlglot and enforce read-only SELECT + LIMIT rules."""
    candidate_sql = state.get("sql_query") or ""
    result = validate_and_sanitize_sql(
        candidate_sql,
        default_limit=_get_default_limit(config),
    )
    if result.is_valid and result.safe_sql:
        return {
            "sql_query": result.safe_sql,
            "validation_error": None,
            "execution_error": None,
        }

    new_retry = state.get("retry_count", 0) + 1
    history = list(state.get("retry_history", []))
    history.append(
        {
            "attempt": new_retry,
            "stage": "validation",
            "sql": candidate_sql,
            "error": result.error or "Unknown SQL validation error.",
        }
    )
    return {
        "validation_error": result.error or "Unknown SQL validation error.",
        "execution_error": None,
        "retry_count": new_retry,
        "retry_history": history,
    }


def execute_sql(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Execute the validated SQL query against DuckDB with a strict timeout."""
    configurable = config.get("configurable", {})
    conn: duckdb.DuckDBPyConnection | None = configurable.get("db_conn")
    sql = state.get("sql_query") or ""

    if conn is None:
        return {
            "execution_error": "No active DuckDB connection configured for this session.",
            "retry_count": _get_max_retries(config),
        }

    timeout_sec = _get_timeout_seconds(config)
    timer = threading.Timer(timeout_sec, conn.interrupt)
    timer.daemon = True
    started = time.perf_counter()

    try:
        timer.start()
        cursor = conn.execute(sql)
        columns = [desc[0] for desc in cursor.description] if cursor.description else []
        raw_rows = cursor.fetchall()
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

        rows = [
            {col: _to_json_value(val) for col, val in zip(columns, row)}
            for row in raw_rows
        ]
        return {
            "result_columns": columns,
            "result_rows": rows,
            "row_count": len(rows),
            "execution_error": None,
            "execution_time_ms": elapsed_ms,
        }
    except duckdb.Error as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        error_msg = str(exc)
        new_retry = state.get("retry_count", 0) + 1
        history = list(state.get("retry_history", []))
        history.append(
            {
                "attempt": new_retry,
                "stage": "execution",
                "sql": sql,
                "error": error_msg,
            }
        )
        return {
            "execution_error": error_msg,
            "retry_count": new_retry,
            "retry_history": history,
            "execution_time_ms": elapsed_ms,
        }
    finally:
        timer.cancel()


def generate_chart_spec(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Ask the LLM for a structured ChartSpec using only column metadata and a 5-row preview."""
    llm: BaseChatModel = _get_llm(config)
    structured_llm = llm.with_structured_output(ChartSpec)

    preview_rows = state.get("result_rows", [])[:5]
    viz_prompt = (
        f"## User Question\n{state['user_prompt']}\n\n"
        f"## Executed SQL\n{state.get('sql_query') or ''}\n\n"
        f"## Result Columns\n{json.dumps(state.get('result_columns', []))}\n\n"
        f"## Total Row Count\n{state.get('row_count', 0)}\n\n"
        f"## First 5 Rows Preview\n{json.dumps(preview_rows, default=str)}"
    )

    spec: ChartSpec = structured_llm.invoke(
        [
            SystemMessage(content=VIZ_GENERATOR_SYSTEM_PROMPT),
            HumanMessage(content=viz_prompt),
        ]
    )
    return {
        "chart_spec": spec.model_dump(),
        "insight_summary": spec.insight_summary,
    }


def build_chart(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Deterministically bind the full SQL result set to the validated ChartSpec."""
    raw_spec = state.get("chart_spec")
    if not raw_spec:
        return {"plotly_figure": None}

    spec = ChartSpec.model_validate(raw_spec)
    figure, resolved_spec = build_plotly_figure(
        spec=spec,
        result_columns=state.get("result_columns", []),
        result_rows=state.get("result_rows", []),
    )
    return {
        "chart_spec": resolved_spec.model_dump(),
        "plotly_figure": figure,
        "insight_summary": resolved_spec.insight_summary,
    }


def _route_after_intent(state: AgentState) -> str:
    if state.get("intent") == "analytics":
        return "prune_schema"
    return "end"


def _route_after_validation(state: AgentState, config: RunnableConfig) -> str:
    if state.get("validation_error") is None:
        return "execute_sql"
    if state.get("retry_count", 0) < _get_max_retries(config):
        return "generate_sql"
    return "end"


def _route_after_execution_factory(include_viz: bool):
    def _route_after_execution(state: AgentState, config: RunnableConfig) -> str:
        if state.get("execution_error") is None:
            return "generate_chart_spec" if include_viz else "end"
        if state.get("retry_count", 0) < _get_max_retries(config):
            return "generate_sql"
        return "end"

    return _route_after_execution


def compile_agent_graph(include_viz: bool = True) -> Any:
    """Build and compile the QueryLens LangGraph SQL + Visualization StateGraph."""
    builder = StateGraph(AgentState)

    builder.add_node("route_intent", route_intent)
    builder.add_node("prune_schema", prune_schema)
    builder.add_node("generate_sql", generate_sql)
    builder.add_node("validate_sql", validate_sql)
    builder.add_node("execute_sql", execute_sql)

    builder.add_edge(START, "route_intent")
    builder.add_conditional_edges(
        "route_intent",
        _route_after_intent,
        {"prune_schema": "prune_schema", "end": END},
    )
    builder.add_edge("prune_schema", "generate_sql")
    builder.add_edge("generate_sql", "validate_sql")
    builder.add_conditional_edges(
        "validate_sql",
        _route_after_validation,
        {"execute_sql": "execute_sql", "generate_sql": "generate_sql", "end": END},
    )

    if include_viz:
        builder.add_node("generate_chart_spec", generate_chart_spec)
        builder.add_node("build_chart", build_chart)
        builder.add_conditional_edges(
            "execute_sql",
            _route_after_execution_factory(include_viz=True),
            {
                "generate_chart_spec": "generate_chart_spec",
                "generate_sql": "generate_sql",
                "end": END,
            },
        )
        builder.add_edge("generate_chart_spec", "build_chart")
        builder.add_edge("build_chart", END)
    else:
        builder.add_conditional_edges(
            "execute_sql",
            _route_after_execution_factory(include_viz=False),
            {"generate_sql": "generate_sql", "end": END},
        )

    return builder.compile()
