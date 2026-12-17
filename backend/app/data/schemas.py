"""Pydantic v2 schema contracts for profiled tables and databases."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def sanitize_single_line_text(value: str, max_length: int = 240) -> str:
    """Strip control characters/newlines and collapse whitespace into single-line text."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", value)
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip()
    return cleaned


class SemanticNote(BaseModel):
    """User-authored semantic annotation or business metric definition for a session."""

    target_type: Literal["table", "column", "metric"]
    target_key: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    synonyms: list[str] = Field(default_factory=list)

    @field_validator("target_key")
    @classmethod
    def _clean_target_key(cls, value: str) -> str:
        cleaned = sanitize_single_line_text(value, max_length=120)
        if not cleaned:
            raise ValueError("target_key cannot be empty.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _clean_description(cls, value: str) -> str:
        cleaned = sanitize_single_line_text(value, max_length=240)
        if not cleaned:
            raise ValueError("description cannot be empty.")
        return cleaned

    @field_validator("synonyms")
    @classmethod
    def _clean_synonyms(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in values:
            item = sanitize_single_line_text(str(raw), max_length=48)
            if item and item.lower() not in seen:
                seen.add(item.lower())
                cleaned.append(item)
            if len(cleaned) >= 5:
                break
        return cleaned


class TablePreviewResponse(BaseModel):
    """Read-only preview rows for a single table in the active session."""

    table_name: str
    total_rows: int
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)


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

    def to_prompt_context(
        self,
        selected_tables: list[str] | None = None,
        semantic_notes: dict[str, SemanticNote] | None = None,
        allowed_tables: set[str] | list[str] | None = None,
    ) -> str:
        """Render a compact, LLM-friendly schema summary with optional semantic glossary notes."""
        table_filter = allowed_tables if allowed_tables is not None else selected_tables
        tables_to_render = (
            [t for t in self.tables if t.name in table_filter]
            if table_filter is not None
            else self.tables
        )
        if not tables_to_render:
            base = f"Source: {self.source_label} ({self.source_type})\nNo tables available."
            if semantic_notes:
                metric_notes = [n for n in semantic_notes.values() if n.target_type == "metric"]
                if metric_notes:
                    lines = [base, "\nBusiness Glossary / Rules:"]
                    for m in metric_notes:
                        desc = sanitize_single_line_text(m.description, max_length=240)
                        syns = ", ".join(sanitize_single_line_text(s, 48) for s in m.synonyms[:5] if s)
                        syn_text = f" [synonyms: {syns}]" if syns else ""
                        lines.append(f"  - {sanitize_single_line_text(m.target_key, 120)}: {desc}{syn_text}")
                    return "\n".join(lines)
            return base

        table_notes: dict[str, SemanticNote] = {}
        column_notes: dict[str, SemanticNote] = {}
        metric_notes: list[SemanticNote] = []
        if semantic_notes:
            for note in semantic_notes.values():
                if note.target_type == "table":
                    table_notes[note.target_key.lower()] = note
                elif note.target_type == "column":
                    column_notes[note.target_key.lower()] = note
                elif note.target_type == "metric":
                    metric_notes.append(note)

        lines: list[str] = [
            f"Database Source: {self.source_label} (type: {self.source_type}, dialect: DuckDB SQL)"
        ]
        for table in tables_to_render:
            source_hint = f" [from '{table.source_name}']" if table.source_name else ""
            t_note = table_notes.get(table.name.lower())
            t_note_suffix = ""
            if t_note:
                t_desc = sanitize_single_line_text(t_note.description, max_length=240)
                t_note_suffix = f" — Note: {t_desc}"
            lines.append(f"\nTABLE {table.name}{source_hint} ({table.row_count} rows){t_note_suffix}:")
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
                c_note = column_notes.get(f"{table.name}.{col.name}".lower())
                if c_note:
                    c_desc = sanitize_single_line_text(c_note.description, max_length=240)
                    syns = ", ".join(sanitize_single_line_text(s, 48) for s in c_note.synonyms[:5] if s)
                    syn_text = f" [synonyms: {syns}]" if syns else ""
                    stats.append(f"note: {c_desc}{syn_text}")
                parts.append(" | ".join(stats))
                lines.append(" — ".join(parts))

        if metric_notes:
            lines.append("\nBusiness Glossary / Rules:")
            for m in metric_notes:
                desc = sanitize_single_line_text(m.description, max_length=240)
                syns = ", ".join(sanitize_single_line_text(s, 48) for s in m.synonyms[:5] if s)
                syn_text = f" [synonyms: {syns}]" if syns else ""
                lines.append(f"  - {sanitize_single_line_text(m.target_key, 120)}: {desc}{syn_text}")

        return "\n".join(lines)
