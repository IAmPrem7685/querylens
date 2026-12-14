"""Pydantic v2 schema contracts for profiled tables and databases."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ColumnProfile(BaseModel):
    """Profile metadata for a single column in a table."""

    name: str
    original_name: str | None = None
    data_type: str
    nullable: bool = True
    null_count: int = 0
    null_pct: float = 0.0
    distinct_count: int = 0
    min_value: str | int | float | None = None
    max_value: str | int | float | None = None
    sample_values: list[Any] = Field(default_factory=list)


class TableProfile(BaseModel):
    """Profile metadata for a single table or sheet."""

    name: str
    source_name: str | None = None
    row_count: int
    columns: list[ColumnProfile] = Field(default_factory=list)


class DatabaseProfile(BaseModel):
    """Full database profile across all loaded tables."""

    source_type: Literal["excel", "csv", "sqlite", "postgres", "mixed"]
    source_label: str
    tables: list[TableProfile] = Field(default_factory=list)

    def to_prompt_context(self, selected_tables: list[str] | None = None) -> str:
        """Render a compact, LLM-friendly schema summary."""
        tables_to_render = (
            [t for t in self.tables if t.name in selected_tables]
            if selected_tables is not None
            else self.tables
        )
        if not tables_to_render:
            return f"Source: {self.source_label} ({self.source_type})\nNo tables available."

        lines: list[str] = [
            f"Database Source: {self.source_label} (type: {self.source_type}, dialect: DuckDB SQL)"
        ]
        for table in tables_to_render:
            source_hint = f" [from '{table.source_name}']" if table.source_name else ""
            lines.append(f"\nTABLE {table.name}{source_hint} ({table.row_count} rows):")
            for col in table.columns:
                parts = [f"  - {col.name} ({col.data_type})"]
                stats: list[str] = [f"distinct={col.distinct_count}"]
                if col.null_pct > 0:
                    stats.append(f"nulls={col.null_pct:.1f}%")
                if col.min_value is not None or col.max_value is not None:
                    stats.append(f"range=[{col.min_value} .. {col.max_value}]")
                if col.sample_values:
                    samples_str = ", ".join(repr(v) for v in col.sample_values[:5])
                    stats.append(f"top_values=[{samples_str}]")
                parts.append(" | ".join(stats))
                lines.append(" — ".join(parts))

        return "\n".join(lines)
