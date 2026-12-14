"""End-to-end CLI smoke test returning SQL, insights, and Plotly JSON for a natural-language prompt."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

from app.agent.graph import compile_agent_graph
from app.agent.state import create_initial_state
from app.data.ingestor import ingest_file
from app.data.profiler import profile_database

DEFAULT_SAMPLES = {
    "ecommerce": Path(__file__).resolve().parents[2] / "sample_data" / "ecommerce.sqlite",
    "sales": Path(__file__).resolve().parents[2] / "sample_data" / "messy_sales.xlsx",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run QueryLens end-to-end on a dataset.")
    parser.add_argument(
        "--dataset",
        default="ecommerce",
        help="Sample key ('ecommerce' or 'sales') or path to .xlsx/.csv/.sqlite file.",
    )
    parser.add_argument(
        "--prompt",
        required=True,
        help="Natural-language analytics question.",
    )
    args = parser.parse_args()

    dataset_path = DEFAULT_SAMPLES.get(args.dataset, Path(args.dataset))
    conn = duckdb.connect(":memory:")
    try:
        ingestion = ingest_file(conn, dataset_path)
        profile = profile_database(conn, ingestion)
        graph = compile_agent_graph(include_viz=True)
        final_state = graph.invoke(
            create_initial_state(
                session_id="cli-session",
                user_prompt=args.prompt,
                database_profile=profile.to_prompt_context(),
            ),
            config={
                "configurable": {
                    "db_conn": conn,
                    "database_profile": profile,
                }
            },
        )
        output = {
            "intent": final_state["intent"],
            "sql_query": final_state["sql_query"],
            "row_count": final_state["row_count"],
            "retry_count": final_state["retry_count"],
            "error": final_state["validation_error"] or final_state["execution_error"],
            "chart_spec": final_state["chart_spec"],
            "insight_summary": final_state["insight_summary"],
            "plotly_figure": final_state["plotly_figure"],
        }
        print(json.dumps(output, indent=2))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
