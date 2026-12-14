"""Schema-driven suggested analytics prompts tailored to the active database."""

from __future__ import annotations

from dataclasses import dataclass

from app.data.schemas import ColumnProfile, DatabaseProfile, TableProfile

_NUMERIC_PREFIXES = (
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "INT",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "FLOAT",
    "DOUBLE",
    "REAL",
    "DECIMAL",
    "NUMERIC",
)
_TEMPORAL_PREFIXES = ("DATE", "TIMESTAMP", "TIME")
_METRIC_PRIORITY_KEYWORDS = (
    "net_revenue",
    "revenue",
    "total_amount",
    "amount",
    "sales",
    "profit",
    "spend",
    "salary",
    "target",
    "price",
    "cost",
    "units",
    "quantity",
    "qty",
    "attainment",
    "discount",
    "score",
    "value",
)
_IGNORED_TEXT_TOKENS = ("email", "phone", "url", "link", "uuid", "hash", "password")


@dataclass
class _TableMeta:
    table: TableProfile
    metrics: list[ColumnProfile]
    dimensions: list[ColumnProfile]
    temporals: list[ColumnProfile]
    entities: list[ColumnProfile]
    id_cols: set[str]


def _human(identifier: str) -> str:
    return identifier.replace("_pct", " percentage").replace("_", " ").strip()


def _total_phrase(metric_txt: str) -> str:
    return metric_txt if metric_txt.startswith("total ") else f"total {metric_txt}"


def _is_id(name: str) -> bool:
    low = name.lower()
    return low == "id" or low.endswith("_id") or low.startswith("id_")


def _is_numeric(col: ColumnProfile) -> bool:
    return col.data_type.upper().startswith(_NUMERIC_PREFIXES)


def _is_temporal(col: ColumnProfile) -> bool:
    upper = col.data_type.upper()
    if upper.startswith(_TEMPORAL_PREFIXES):
        return True
    low = col.name.lower()
    return (
        upper == "VARCHAR"
        and col.distinct_count > 1
        and any(tok in low for tok in ("date", "timestamp", "created_at", "updated_at", "month"))
    )


def _is_ignored_text(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in _IGNORED_TEXT_TOKENS)


def _metric_score(col: ColumnProfile) -> tuple[int, int]:
    low = col.name.lower()
    for rank, kw in enumerate(_METRIC_PRIORITY_KEYWORDS):
        if kw in low:
            return (rank, -col.distinct_count)
    return (len(_METRIC_PRIORITY_KEYWORDS), -col.distinct_count)


def _analyze_table(table: TableProfile) -> _TableMeta:
    metrics: list[ColumnProfile] = []
    dimensions: list[ColumnProfile] = []
    temporals: list[ColumnProfile] = []
    entities: list[ColumnProfile] = []
    id_cols: set[str] = set()

    for col in table.columns:
        if _is_id(col.name):
            id_cols.add(col.name.lower())
            continue
        if _is_temporal(col):
            temporals.append(col)
            continue
        if _is_numeric(col):
            if col.distinct_count > 1 or table.row_count <= 1:
                metrics.append(col)
            continue
        if _is_ignored_text(col.name):
            continue
        if 2 <= col.distinct_count <= 25:
            dimensions.append(col)
        elif col.distinct_count > 2:
            entities.append(col)

    metrics.sort(key=_metric_score)
    # Prefer human-friendly categorical labels over IDs/codes for dimensions and entities.
    dimensions.sort(key=lambda c: (0 if c.distinct_count <= 12 else 1, c.distinct_count))
    entities.sort(key=lambda c: (0 if "name" in c.name.lower() else 1, c.distinct_count))

    return _TableMeta(
        table=table,
        metrics=metrics,
        dimensions=dimensions,
        temporals=temporals,
        entities=entities,
        id_cols=id_cols,
    )


def _pick_primary_fact(metas: list[_TableMeta]) -> _TableMeta:
    def score(m: _TableMeta) -> tuple[int, int, int]:
        return (
            1 if m.metrics else 0,
            1 if (m.dimensions or m.temporals) else 0,
            m.table.row_count,
        )

    return max(metas, key=score)


def _find_joined_pairs(metas: list[_TableMeta], fact: _TableMeta) -> list[_TableMeta]:
    joined: list[_TableMeta] = []
    for meta in metas:
        if meta.table.name == fact.table.name:
            continue
        if fact.id_cols & meta.id_cols:
            joined.append(meta)
    return joined


def generate_suggested_prompts(profile: DatabaseProfile, max_prompts: int = 4) -> list[str]:
    """Generate tailored analytics questions directly from the profiled schema."""
    if not profile.tables:
        return []

    metas = [_analyze_table(t) for t in profile.tables]
    fact = _pick_primary_fact(metas)
    joined_metas = _find_joined_pairs(metas, fact)
    single_table = len(metas) == 1

    suggestions: list[str] = []

    def add(prompt: str) -> None:
        cleaned = " ".join(prompt.split())
        if cleaned not in suggestions and len(suggestions) < max_prompts:
            suggestions.append(cleaned)

    primary_metric = fact.metrics[0] if fact.metrics else None
    secondary_metric = fact.metrics[1] if len(fact.metrics) > 1 else None
    fact_label = "" if single_table else f" in {_human(fact.table.name)}"

    # 1. Primary metric breakdown by dimension (preferring joined dimension or fact dimension).
    if primary_metric:
        metric_txt = _human(primary_metric.name)
        total_metric = _total_phrase(metric_txt)
        joined_dim = next(
            ((jm.table, jm.dimensions[0]) for jm in joined_metas if jm.dimensions),
            None,
        )
        if joined_dim:
            j_tbl, j_col = joined_dim
            dim_txt = _human(j_col.name)
            add(f"Show {total_metric} and record count by {dim_txt} ({_human(j_tbl.name)})")
        elif fact.dimensions:
            add(f"Compare {total_metric} by {_human(fact.dimensions[0].name)}{fact_label}")
        elif fact.entities:
            add(f"Compare {total_metric} by {_human(fact.entities[0].name)}{fact_label}")

    # 2. Temporal trend if a date/timestamp column exists anywhere.
    temporal_pair = next(
        ((m, m.temporals[0]) for m in [fact, *metas] if m.temporals and (m.metrics or primary_metric)),
        None,
    )
    if temporal_pair:
        t_meta, t_col = temporal_pair
        t_metric = t_meta.metrics[0] if t_meta.metrics else primary_metric
        if t_metric:
            add(
                f"Show monthly {_human(t_metric.name)} trend over time by {_human(t_col.name)}"
            )

    # 3. Top-N entity ranking (or secondary dimension ranking).
    if primary_metric:
        metric_txt = _human(primary_metric.name)
        total_metric = _total_phrase(metric_txt)
        entity_col = (
            fact.entities[0]
            if fact.entities
            else next((jm.entities[0] for jm in joined_metas if jm.entities), None)
        )
        if entity_col is not None:
            add(f"Top 5 {_human(entity_col.name)} by {total_metric}")
        elif len(fact.dimensions) > 1:
            add(f"Compare {total_metric} by {_human(fact.dimensions[1].name)}{fact_label}")

    # 4. Cross-table shared-dimension comparison OR secondary metric / distribution breakdown.
    other_with_shared_dim = None
    for other in metas:
        if other.table.name == fact.table.name or not other.metrics:
            continue
        fact_dims = {d.name for d in fact.dimensions}
        other_dims = {d.name for d in other.dimensions}
        shared = sorted(fact_dims & other_dims)
        if shared and primary_metric:
            other_with_shared_dim = (other, shared[0], other.metrics[0])
            break

    if other_with_shared_dim and primary_metric:
        _, shared_dim, other_metric = other_with_shared_dim
        add(
            f"Compare {_total_phrase(_human(primary_metric.name))} vs {_human(other_metric.name)} by {_human(shared_dim)}"
        )
    elif secondary_metric and (fact.dimensions or fact.entities):
        group_col = fact.entities[0] if fact.entities else fact.dimensions[0]
        add(
            f"Which {_human(group_col.name)} has the highest average {_human(secondary_metric.name)}?"
        )
    elif len(fact.dimensions) >= 2:
        add(
            f"Record count breakdown by {_human(fact.dimensions[0].name)} and {_human(fact.dimensions[1].name)}{fact_label}"
        )

    # 5. Additional fallback ideas using any remaining dimensions, metrics, or tables.
    for meta in metas:
        if len(suggestions) >= max_prompts:
            break
        tbl_hint = "" if single_table else f" from {_human(meta.table.name)}"
        if meta.metrics and meta.dimensions:
            add(
                f"Compare average {_human(meta.metrics[0].name)} across {_human(meta.dimensions[0].name)}{tbl_hint}"
            )
        elif meta.dimensions:
            add(f"Count records by {_human(meta.dimensions[0].name)}{tbl_hint}")
        elif meta.metrics:
            add(f"Show summary statistics for {_human(meta.metrics[0].name)}{tbl_hint}")

    if len(suggestions) < max_prompts:
        first_tbl = fact.table.name
        add(f"Show top 10 rows from {_human(first_tbl)}")

    return suggestions[:max_prompts]
