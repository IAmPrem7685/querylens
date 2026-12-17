"""System and user prompt templates for QueryLens LangGraph nodes."""

from __future__ import annotations

import json
from typing import Any

ROUTER_SYSTEM_PROMPT = """You are the intent router for QueryLens, an AI data analytics and visualization assistant.

Given the available database schema, recent conversation history, and the user's latest prompt, classify the intent into one of:
1. "analytics": The prompt can be answered by querying the available tables (including follow-up refinements like "now filter to Q3", "break down by region", "sort descending", or "show top 5").
2. "clarify": The prompt relates to data analysis, but is too vague or ambiguous to write a faithful SQL query (e.g., "show me the best ones" without metric or entity, or asks for a metric/column that doesn't exist and needs user clarification). Provide a concise, helpful `clarification_message` referencing real columns/tables.
3. "out_of_scope": The prompt is completely unrelated to the loaded data (e.g., general trivia, creative writing, weather, coding help) OR explicitly asks to modify/delete/drop database tables or files. Provide a brief `clarification_message` explaining that QueryLens only performs read-only analytics on the loaded dataset.

When intent is "analytics", list all table names needed in `relevant_tables` (including tables referenced in prior turns if this is a follow-up)."""


SQL_GENERATOR_SYSTEM_PROMPT = """You are an expert DuckDB SQL engineer for QueryLens.

Your job is to write a single, accurate, read-only DuckDB SQL query (`SELECT` or `WITH ... SELECT`) that answers the user's question using ONLY the tables and columns shown in the schema below.

Strict Rules:
1. Read-only ONLY: NEVER emit DROP, DELETE, UPDATE, INSERT, ALTER, CREATE, ATTACH, COPY, PRAGMA, or multiple statements.
2. Dialect: Use valid DuckDB SQL syntax (e.g., `DATE_TRUNC('month', col)`, `EXTRACT(QUARTER FROM col)`, `STRFTIME(col, '%Y-%m')`, `ROUND(val, 2)`).
3. Exact Identifiers: Only reference table and column names present in the schema. Always use explicit table aliases on JOINs.
4. Meaningful Aliases: Give computed expressions clear snake_case aliases (e.g., `total_revenue`, `order_count`, `avg_discount_pct`).
5. Follow-up Edits: If recent conversation history includes a previous SQL query and the user asks a follow-up (e.g., "now filter to Q3" or "break that down by category"), modify/extend the previous SQL logic faithfully.
6. Self-Correction: If a previous SQL attempt and error trace are provided, carefully diagnose the exact error (missing column, syntax error, type mismatch, or guardrail violation) and fix it.
7. Fan-Out Prevention: When aggregating metrics from two or more separate one-to-many child tables (e.g., subscriptions AND support_tickets, or sales AND targets), pre-aggregate each child table in separate CTEs before joining—never join two 1-to-many child tables directly before SUM/COUNT.
8. Business Glossary & Notes: Treat column notes, synonyms, and Business Glossary / Rules in the schema context as authoritative business definitions and apply their exact filters/formulas over default assumptions.
9. Return concise `sql_reasoning` and raw executable SQL in `sql_query` (no markdown fences)."""


VIZ_GENERATOR_SYSTEM_PROMPT = """You are a data visualization architect for QueryLens.

Given the user's question, executed SQL query, result column names, total row count, and up to 5 sample rows, output a structured `ChartSpec` choosing the clearest visualization.

Rules:
1. Zero-Hallucination Binding: NEVER invent or hardcode numbers. Only reference exact column names from `result_columns`.
2. Chart Selection:
   - Single scalar result (1 row, 1 numeric column) -> `chart_type="kpi"` with `y_columns=[col]`.
   - Time/date progression -> `line` (or `bar` if few discrete periods).
   - Category comparison -> `bar` (use `color_column` for grouped/stacked comparisons).
   - Part-to-whole (<= 8 categories, 1 numeric column) -> `pie` or `bar`.
   - Correlation between 2 numeric columns -> `scatter`.
   - Distribution of 1 numeric column -> `histogram` with `x_column`.
   - 2 categorical axes + 1 numeric metric -> `heatmap`.
   - Multi-column detail listing or fallback -> `table`.
3. Provide a clear `title`, descriptive `x_label`/`y_label`, and a concise, factual `insight_summary` grounded strictly in the query and preview rows."""


def format_chat_history(chat_history: list[dict[str, Any]], max_turns: int = 3) -> str:
    """Format recent conversation turns for router and SQL generation prompts."""
    if not chat_history:
        return "None (first turn)."

    recent = chat_history[-max_turns:]
    lines: list[str] = []
    for idx, turn in enumerate(recent, start=1):
        prompt = turn.get("user_prompt", "")
        sql = turn.get("sql_query")
        spec = turn.get("chart_spec")
        lines.append(f"Turn {idx} User: {prompt}")
        if sql:
            lines.append(f"Turn {idx} SQL: {sql}")
        if spec:
            lines.append(f"Turn {idx} ChartSpec: {json.dumps(spec, default=str)}")
    return "\n".join(lines)


def build_sql_user_prompt(
    user_prompt: str,
    database_profile: str,
    chat_history: list[dict[str, Any]],
    failed_sql: str | None = None,
    error_trace: str | None = None,
) -> str:
    """Assemble the user message for SQL generation or self-correction."""
    sections = [
        f"## Available Schema\n{database_profile}",
        f"## Recent Conversation History\n{format_chat_history(chat_history)}",
        f"## User Question\n{user_prompt}",
    ]
    if failed_sql and error_trace:
        sections.append(
            "## Previous Failed Attempt (Please Fix)\n"
            f"Failed SQL:\n{failed_sql}\n\n"
            f"Error Trace:\n{error_trace}"
        )
    return "\n\n".join(sections)
