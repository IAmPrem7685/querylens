"""Phase 2 tests for LangGraph SQL generation, schema pruning, and self-correction retries."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel

from app.agent.graph import compile_agent_graph
from app.agent.state import ChartSpec, RouterDecision, SQLGenerationOutput, create_initial_state
from app.data.ingestor import ingest_excel, ingest_sqlite
from app.data.profiler import profile_database

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_data"
ECOMMERCE_SQLITE = SAMPLE_DIR / "ecommerce.sqlite"
MESSY_XLSX = SAMPLE_DIR / "messy_sales.xlsx"


class ScriptedStructuredRunnable:
    """Deterministic fake runnable returning queued Pydantic structured responses."""

    def __init__(self, responses: list[BaseModel], recorded_prompts: list[str]) -> None:
        self._responses = responses
        self._recorded_prompts = recorded_prompts

    def invoke(self, messages: list[Any], **kwargs: Any) -> BaseModel:
        content = "\n".join(str(getattr(m, "content", m)) for m in messages)
        self._recorded_prompts.append(content)
        if not self._responses:
            raise AssertionError("ScriptedFakeLLM ran out of responses.")
        return self._responses.pop(0)


class ScriptedFakeLLM:
    """Fake BaseChatModel supporting `.with_structured_output(schema)`."""

    def __init__(
        self,
        router_decisions: list[RouterDecision],
        sql_outputs: list[SQLGenerationOutput],
        chart_specs: list[ChartSpec] | None = None,
    ) -> None:
        self.router_decisions = list(router_decisions)
        self.sql_outputs = list(sql_outputs)
        self.chart_specs = list(chart_specs) if chart_specs is not None else [
            ChartSpec(
                chart_type="table",
                title="Query Result",
                insight_summary="Deterministic table summary.",
            )
        ]
        self.router_prompts: list[str] = []
        self.sql_prompts: list[str] = []
        self.viz_prompts: list[str] = []

    def with_structured_output(self, schema: type[BaseModel]) -> ScriptedStructuredRunnable:
        if schema is RouterDecision:
            return ScriptedStructuredRunnable(self.router_decisions, self.router_prompts)
        if schema is SQLGenerationOutput:
            return ScriptedStructuredRunnable(self.sql_outputs, self.sql_prompts)
        if schema is ChartSpec:
            return ScriptedStructuredRunnable(self.chart_specs, self.viz_prompts)
        raise ValueError(f"Unexpected schema requested in fake LLM: {schema}")


def test_multitable_join_over_ecommerce_sqlite() -> None:
    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_sqlite(conn, ECOMMERCE_SQLITE)
        profile = profile_database(conn, ingestion)

        fake_llm = ScriptedFakeLLM(
            router_decisions=[
                RouterDecision(
                    intent="analytics",
                    relevant_tables=["orders", "products"],
                )
            ],
            sql_outputs=[
                SQLGenerationOutput(
                    sql_query=(
                        "SELECT p.category, ROUND(SUM(o.total_amount), 2) AS total_revenue, "
                        "SUM(o.quantity) AS units_sold "
                        "FROM orders o JOIN products p ON o.product_id = p.product_id "
                        "GROUP BY p.category ORDER BY total_revenue DESC"
                    ),
                    sql_reasoning="Join orders with products to sum revenue and quantity per category.",
                )
            ],
        )

        graph = compile_agent_graph()
        init_state = create_initial_state(
            session_id="test-sqlite",
            user_prompt="Show total revenue and units sold by product category",
            database_profile=profile.to_prompt_context(),
        )
        final_state = graph.invoke(
            init_state,
            config={
                "configurable": {
                    "llm": fake_llm,
                    "db_conn": conn,
                    "database_profile": profile,
                }
            },
        )

        assert final_state["intent"] == "analytics"
        assert final_state["validation_error"] is None
        assert final_state["execution_error"] is None
        assert final_state["retry_count"] == 0
        assert final_state["row_count"] == 3
        assert final_state["result_columns"] == ["category", "total_revenue", "units_sold"]
        assert "LIMIT 5000" in final_state["sql_query"].upper()
        # Verify schema pruning excluded unrelated 'customers' table from SQL prompt.
        assert "TABLE orders" in fake_llm.sql_prompts[0]
        assert "TABLE products" in fake_llm.sql_prompts[0]
        assert "TABLE customers" not in fake_llm.sql_prompts[0]
    finally:
        conn.close()


def test_forced_error_self_correction_recovers_within_3_retries() -> None:
    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_sqlite(conn, ECOMMERCE_SQLITE)
        profile = profile_database(conn, ingestion)

        fake_llm = ScriptedFakeLLM(
            router_decisions=[
                RouterDecision(intent="analytics", relevant_tables=["orders"])
            ],
            sql_outputs=[
                # Attempt 1: broken column name -> triggers DuckDB execution error
                SQLGenerationOutput(
                    sql_query="SELECT status_name, COUNT(*) AS cnt FROM orders GROUP BY status_name",
                    sql_reasoning="First attempt using guessed column name.",
                ),
                # Attempt 2: forbidden mutating SQL -> triggers sqlglot guardrail validation error
                SQLGenerationOutput(
                    sql_query="DROP TABLE orders",
                    sql_reasoning="Broken attempt hitting guardrail.",
                ),
                # Attempt 3: valid DuckDB SQL -> recovers cleanly
                SQLGenerationOutput(
                    sql_query=(
                        "SELECT order_status, COUNT(*) AS order_count "
                        "FROM orders GROUP BY order_status ORDER BY order_count DESC"
                    ),
                    sql_reasoning="Corrected to use order_status column from orders table.",
                ),
            ],
        )

        graph = compile_agent_graph()
        init_state = create_initial_state(
            session_id="test-retry",
            user_prompt="Count orders by status",
            database_profile=profile.to_prompt_context(),
        )
        final_state = graph.invoke(
            init_state,
            config={
                "configurable": {
                    "llm": fake_llm,
                    "db_conn": conn,
                    "database_profile": profile,
                    "max_retries": 3,
                }
            },
        )

        assert final_state["validation_error"] is None
        assert final_state["execution_error"] is None
        assert final_state["retry_count"] == 2
        assert len(final_state["retry_history"]) == 2
        assert final_state["retry_history"][0]["stage"] == "execution"
        assert "status_name" in final_state["retry_history"][0]["error"]
        assert final_state["retry_history"][1]["stage"] == "validation"
        assert "Drop" in final_state["retry_history"][1]["error"]

        # Verify the error trace & failed SQL were injected into subsequent LLM prompts.
        assert "status_name" in fake_llm.sql_prompts[1]
        assert "Previous Failed Attempt" in fake_llm.sql_prompts[1]
        assert "DROP TABLE orders" in fake_llm.sql_prompts[2]

        assert final_state["row_count"] == 4
        total_orders = sum(r["order_count"] for r in final_state["result_rows"])
        assert total_orders == 200
    finally:
        conn.close()


def test_max_retries_exceeded_fails_gracefully() -> None:
    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_sqlite(conn, ECOMMERCE_SQLITE)
        profile = profile_database(conn, ingestion)

        fake_llm = ScriptedFakeLLM(
            router_decisions=[
                RouterDecision(intent="analytics", relevant_tables=["orders"])
            ],
            sql_outputs=[
                SQLGenerationOutput(
                    sql_query="SELECT missing_col_1 FROM orders",
                    sql_reasoning="Bad attempt 1",
                ),
                SQLGenerationOutput(
                    sql_query="SELECT missing_col_2 FROM orders",
                    sql_reasoning="Bad attempt 2",
                ),
                SQLGenerationOutput(
                    sql_query="SELECT missing_col_3 FROM orders",
                    sql_reasoning="Bad attempt 3",
                ),
            ],
        )

        graph = compile_agent_graph()
        init_state = create_initial_state(
            session_id="test-fail-graceful",
            user_prompt="Get missing metric",
            database_profile=profile.to_prompt_context(),
        )
        final_state = graph.invoke(
            init_state,
            config={
                "configurable": {
                    "llm": fake_llm,
                    "db_conn": conn,
                    "database_profile": profile,
                    "max_retries": 3,
                }
            },
        )

        assert final_state["retry_count"] == 3
        assert final_state["execution_error"] is not None
        assert "missing_col_3" in final_state["execution_error"]
        assert len(final_state["retry_history"]) == 3
        assert final_state["row_count"] == 0
    finally:
        conn.close()


def test_followup_edit_on_messy_sales_excel() -> None:
    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_excel(conn, MESSY_XLSX)
        profile = profile_database(conn, ingestion)

        prior_history = [
            {
                "user_prompt": "Total net revenue by region",
                "sql_query": (
                    "SELECT region, ROUND(SUM(net_revenue), 2) AS total_net_revenue "
                    "FROM sales_transactions GROUP BY region ORDER BY total_net_revenue DESC LIMIT 5000"
                ),
                "chart_spec": {"chart_type": "bar", "x_column": "region", "y_columns": ["total_net_revenue"]},
            }
        ]

        fake_llm = ScriptedFakeLLM(
            router_decisions=[
                # Intentionally leave relevant_tables empty to verify follow-up history preserves table!
                RouterDecision(intent="analytics", relevant_tables=[])
            ],
            sql_outputs=[
                SQLGenerationOutput(
                    sql_query=(
                        "SELECT region, ROUND(SUM(net_revenue), 2) AS total_net_revenue "
                        "FROM sales_transactions "
                        "WHERE EXTRACT(QUARTER FROM order_date) = 3 "
                        "GROUP BY region ORDER BY total_net_revenue DESC"
                    ),
                    sql_reasoning="Filtered the prior regional net revenue query to Q3.",
                )
            ],
        )

        graph = compile_agent_graph()
        init_state = create_initial_state(
            session_id="test-followup",
            user_prompt="now filter to Q3",
            database_profile=profile.to_prompt_context(),
            chat_history=prior_history,
        )
        final_state = graph.invoke(
            init_state,
            config={
                "configurable": {
                    "llm": fake_llm,
                    "db_conn": conn,
                    "database_profile": profile,
                }
            },
        )

        assert final_state["execution_error"] is None
        assert final_state["validation_error"] is None
        assert "sales_transactions" in final_state["selected_tables"]
        assert "Total net revenue by region" in fake_llm.sql_prompts[0]
        assert final_state["row_count"] == 4
        assert all(r["total_net_revenue"] > 0 for r in final_state["result_rows"])
    finally:
        conn.close()


def test_clarify_and_out_of_scope_intents() -> None:
    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_sqlite(conn, ECOMMERCE_SQLITE)
        profile = profile_database(conn, ingestion)

        for intent, msg in [
            ("clarify", "Which metric would you like to rank by — revenue or order count?"),
            ("out_of_scope", "I only answer read-only analytics questions on your loaded data."),
        ]:
            fake_llm = ScriptedFakeLLM(
                router_decisions=[RouterDecision(intent=intent, clarification_message=msg)],  # type: ignore[arg-type]
                sql_outputs=[],
            )
            graph = compile_agent_graph()
            init_state = create_initial_state(
                session_id=f"test-{intent}",
                user_prompt="Show me the best ones" if intent == "clarify" else "Write a haiku",
                database_profile=profile.to_prompt_context(),
            )
            final_state = graph.invoke(
                init_state,
                config={"configurable": {"llm": fake_llm, "db_conn": conn, "database_profile": profile}},
            )
            assert final_state["intent"] == intent
            assert final_state["clarification_message"] == msg
            assert final_state["sql_query"] is None
            assert len(fake_llm.sql_prompts) == 0
    finally:
        conn.close()


def test_execution_timeout_interrupts_runaway_query() -> None:
    conn = duckdb.connect(":memory:")
    try:
        fake_llm = ScriptedFakeLLM(
            router_decisions=[RouterDecision(intent="analytics", relevant_tables=[])],
            sql_outputs=[
                SQLGenerationOutput(
                    sql_query=(
                        "WITH RECURSIVE t(x) AS ("
                        "SELECT 1 UNION ALL SELECT x + 1 FROM t WHERE x < 50000000"
                        ") SELECT COUNT(*) AS cnt FROM t"
                    ),
                    sql_reasoning="Heavy recursive query to verify timeout interrupt.",
                )
            ],
        )
        graph = compile_agent_graph()
        init_state = create_initial_state(
            session_id="test-timeout",
            user_prompt="Run slow query",
            database_profile="No tables",
        )
        final_state = graph.invoke(
            init_state,
            config={
                "configurable": {
                    "llm": fake_llm,
                    "db_conn": conn,
                    "max_retries": 1,
                    "timeout_seconds": 1,
                }
            },
        )
        assert final_state["execution_error"] is not None
        assert "interrupt" in final_state["execution_error"].lower()
        assert final_state["retry_count"] == 1
    finally:
        conn.close()
