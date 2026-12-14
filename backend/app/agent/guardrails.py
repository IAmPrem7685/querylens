"""AST-level SQL safety validation and LIMIT enforcement using sqlglot."""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

_ALLOWED_ROOT_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except)

_FORBIDDEN_EXPR_NAMES = (
    "Drop",
    "Delete",
    "Update",
    "Insert",
    "Create",
    "Alter",
    "Command",
    "Attach",
    "Detach",
    "Copy",
    "Merge",
    "TruncateTable",
    "Pragma",
    "Set",
    "Use",
    "LoadData",
    "Export",
    "Grant",
    "Revoke",
    "Commit",
    "Rollback",
    "Transaction",
    "Into",
)

_FORBIDDEN_EXPR_TYPES: tuple[type[exp.Expression], ...] = tuple(
    cls for name in _FORBIDDEN_EXPR_NAMES if (cls := getattr(exp, name, None)) is not None
)

_FORBIDDEN_FUNCTION_NAMES = frozenset(
    {
        "read_csv",
        "read_csv_auto",
        "read_parquet",
        "read_json",
        "read_json_auto",
        "read_ndjson",
        "read_ndjson_auto",
        "read_text",
        "read_blob",
        "glob",
        "http_get",
        "http_post",
        "postgres_scan",
        "postgres_query",
        "sqlite_scan",
        "mysql_scan",
        "duckdb_secrets",
        "duckdb_extensions",
        "duckdb_settings",
        "current_setting",
        "getenv",
        "copy_to",
        "parquet_scan",
        "csv_scan",
    }
)

_FORBIDDEN_NODE_CLASS_NAMES = frozenset({"ReadCSV", "ReadParquet", "ReadJSON"})


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating and normalizing a candidate SQL query."""

    is_valid: bool
    safe_sql: str | None = None
    error: str | None = None


def validate_and_sanitize_sql(sql: str, default_limit: int = 5000) -> ValidationResult:
    """Parse SQL into a DuckDB AST, enforce read-only SELECT rules, and inject/clamp LIMIT."""
    if not sql or not sql.strip():
        return ValidationResult(is_valid=False, error="SQL query is empty.")

    cleaned_raw = sql.strip()
    # Strip markdown code fences if an LLM accidentally wraps SQL.
    if cleaned_raw.startswith("```"):
        lines = cleaned_raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned_raw = "\n".join(lines).strip()

    if not cleaned_raw:
        return ValidationResult(is_valid=False, error="SQL query is empty.")

    try:
        statements = [stmt for stmt in sqlglot.parse(cleaned_raw, read="duckdb") if stmt is not None]
    except ParseError as exc:
        return ValidationResult(is_valid=False, error=f"SQL syntax error: {exc}")

    if len(statements) == 0:
        return ValidationResult(is_valid=False, error="SQL query contains no executable statement.")
    if len(statements) > 1:
        return ValidationResult(
            is_valid=False,
            error="Multi-statement SQL queries are forbidden. Provide a single SELECT query.",
        )

    stmt = statements[0]
    if not isinstance(stmt, _ALLOWED_ROOT_TYPES):
        return ValidationResult(
            is_valid=False,
            error=(
                f"Only read-only SELECT / WITH ... SELECT queries are allowed; "
                f"got '{type(stmt).__name__}'."
            ),
        )

    # Walk AST to reject mutating constructs, SELECT INTO, and external file/network functions.
    for node in stmt.walk():
        if _FORBIDDEN_EXPR_TYPES and isinstance(node, _FORBIDDEN_EXPR_TYPES):
            return ValidationResult(
                is_valid=False,
                error=f"Forbidden SQL operation '{type(node).__name__}' detected.",
            )
        if type(node).__name__ in _FORBIDDEN_NODE_CLASS_NAMES:
            return ValidationResult(
                is_valid=False,
                error=f"Forbidden external file-access expression '{type(node).__name__}' detected.",
            )
        if isinstance(node, exp.Anonymous):
            fn_name = (node.name or "").lower()
            if fn_name in _FORBIDDEN_FUNCTION_NAMES:
                return ValidationResult(
                    is_valid=False,
                    error=f"Forbidden function '{node.name}' is not allowed in read-only queries.",
                )
        elif isinstance(node, exp.Func):
            fn_name = node.sql_name().lower()
            if fn_name in _FORBIDDEN_FUNCTION_NAMES:
                return ValidationResult(
                    is_valid=False,
                    error=f"Forbidden function '{fn_name}' is not allowed in read-only queries.",
                )

    # Enforce LIMIT <= default_limit.
    existing_limit = stmt.args.get("limit")
    should_set_limit = False
    if existing_limit is None:
        should_set_limit = True
    else:
        limit_expr = existing_limit.expression
        if isinstance(limit_expr, exp.Literal) and limit_expr.is_int:
            try:
                limit_val = int(limit_expr.this)
                if limit_val <= 0 or limit_val > default_limit:
                    should_set_limit = True
            except ValueError:
                should_set_limit = True
        else:
            # Clamp LIMIT ALL or expression-based limits.
            should_set_limit = True

    if should_set_limit:
        stmt = stmt.limit(default_limit)

    try:
        safe_sql = stmt.sql(dialect="duckdb")
    except Exception as exc:  # pragma: no cover - defensive dialect transpilation guard
        return ValidationResult(is_valid=False, error=f"Failed to transpile SQL to DuckDB: {exc}")

    return ValidationResult(is_valid=True, safe_sql=safe_sql)
