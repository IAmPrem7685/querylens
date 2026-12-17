import { useEffect, useMemo, useState } from "react";
import {
  BookOpen,
  Calendar,
  Check,
  ChevronDown,
  ChevronRight,
  Eye,
  Hash,
  KeyRound,
  Pencil,
  Plus,
  Search,
  Table2,
  Trash2,
  Type,
  X,
} from "lucide-react";
import type {
  ColumnProfile,
  DatabaseProfile,
  SemanticNote,
  TableProfile,
} from "../types";

type RoleFilter = "all" | "metrics" | "dates" | "text" | "ids" | "nulls";
type ColumnRole = "metric" | "date" | "id" | "text";

const FILTER_CHIPS: { id: RoleFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "metrics", label: "Metrics" },
  { id: "dates", label: "Dates" },
  { id: "text", label: "Text" },
  { id: "ids", label: "IDs" },
  { id: "nulls", label: "Has Nulls" },
];

const NUMERIC_PREFIXES = [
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
];

const TEMPORAL_PREFIXES = ["DATE", "TIMESTAMP", "TIME"];

function isNumericType(dataType: string): boolean {
  const upper = dataType.toUpperCase();
  return NUMERIC_PREFIXES.some((p) => upper.startsWith(p));
}

function isTemporalType(dataType: string): boolean {
  const upper = dataType.toUpperCase();
  return TEMPORAL_PREFIXES.some((p) => upper.startsWith(p));
}

function isIdColumn(col: ColumnProfile, table: TableProfile): boolean {
  const lower = col.name.toLowerCase();
  if (lower === "id" || lower.endsWith("_id")) return true;
  if (table.row_count > 1 && !isTemporalType(col.data_type)) {
    const upper = col.data_type.toUpperCase();
    const isIntOrString =
      upper.startsWith("INT") ||
      upper.startsWith("BIGINT") ||
      upper.startsWith("SMALLINT") ||
      upper.startsWith("VARCHAR") ||
      upper.startsWith("TEXT") ||
      upper.startsWith("UUID");
    if (isIntOrString && col.distinct_count / table.row_count >= 0.98) {
      return true;
    }
  }
  return false;
}

function classifyColumnRole(col: ColumnProfile, table: TableProfile): ColumnRole {
  if (isIdColumn(col, table)) return "id";
  if (isTemporalType(col.data_type)) return "date";
  if (isNumericType(col.data_type)) return "metric";
  return "text";
}

function matchesRoleFilter(col: ColumnProfile, table: TableProfile, filter: RoleFilter): boolean {
  if (filter === "all") return true;
  if (filter === "nulls") return col.null_pct > 0;
  if (filter === "ids") return isIdColumn(col, table);
  if (filter === "dates") return isTemporalType(col.data_type);
  if (filter === "metrics") return isNumericType(col.data_type) && !isIdColumn(col, table);
  if (filter === "text") {
    return !isNumericType(col.data_type) && !isTemporalType(col.data_type);
  }
  return true;
}

function formatCardinality(col: ColumnProfile, table: TableProfile): string {
  if (table.row_count > 0 && col.distinct_count >= table.row_count && col.null_count === 0) {
    return "Unique ID";
  }
  if (col.distinct_count > 0 && col.distinct_count <= 25) {
    return `Low cardinality · ${col.distinct_count} values`;
  }
  return `${col.distinct_count.toLocaleString()} distinct`;
}

function formatSampleToken(value: unknown): string {
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  const escaped = String(value).replace(/'/g, "''");
  return `'${escaped}'`;
}

interface SchemaExplorerProps {
  profile: DatabaseProfile;
  glossaryNotes: SemanticNote[];
  glossarySaving: boolean;
  glossaryError: string | null;
  onPreviewTable: (tableName: string) => void;
  onInsertPromptToken: (token: string) => void;
  onUpsertNote: (note: SemanticNote) => Promise<void>;
  onDeleteNote: (targetKey: string) => Promise<void>;
}

export function SchemaExplorer({
  profile,
  glossaryNotes,
  glossarySaving,
  glossaryError,
  onPreviewTable,
  onInsertPromptToken,
  onUpsertNote,
  onDeleteNote,
}: SchemaExplorerProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState<RoleFilter>("all");
  const [expandedTables, setExpandedTables] = useState<Record<string, boolean>>({});
  const [expandedCols, setExpandedCols] = useState<Record<string, boolean>>({});
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Inline editor state for table/column semantic notes
  const [editingTarget, setEditingTarget] = useState<{
    targetType: "table" | "column";
    targetKey: string;
  } | null>(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [synonymsDraft, setSynonymsDraft] = useState("");

  // Collapsible Business Glossary state
  const [glossaryOpen, setGlossaryOpen] = useState(false);
  const [addingMetric, setAddingMetric] = useState(false);
  const [metricKeyDraft, setMetricKeyDraft] = useState("");
  const [metricDescDraft, setMetricDescDraft] = useState("");
  const [metricSynDraft, setMetricSynDraft] = useState("");

  useEffect(() => {
    if (!copiedKey) return;
    const t = window.setTimeout(() => setCopiedKey(null), 1100);
    return () => window.clearTimeout(t);
  }, [copiedKey]);

  const notesByLookup = useMemo(() => {
    const map = new Map<string, SemanticNote>();
    for (const note of glossaryNotes) {
      map.set(`${note.target_type}:${note.target_key.toLowerCase()}`, note);
    }
    return map;
  }, [glossaryNotes]);

  const getTableNote = (tableName: string) =>
    notesByLookup.get(`table:${tableName.toLowerCase()}`);

  const getColumnNote = (tableName: string, colName: string) =>
    notesByLookup.get(`column:${tableName.toLowerCase()}.${colName.toLowerCase()}`);

  const triggerInsert = (token: string, key: string) => {
    onInsertPromptToken(token);
    setCopiedKey(key);
  };

  const openNoteEditor = (targetType: "table" | "column", targetKey: string) => {
    const existing = notesByLookup.get(`${targetType}:${targetKey.toLowerCase()}`);
    setEditingTarget({ targetType, targetKey });
    setNoteDraft(existing?.description ?? "");
    setSynonymsDraft(existing?.synonyms.join(", ") ?? "");
  };

  const handleSaveInlineNote = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingTarget || !noteDraft.trim()) return;
    const synonyms = synonymsDraft
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 5);
    await onUpsertNote({
      target_type: editingTarget.targetType,
      target_key: editingTarget.targetKey,
      description: noteDraft.trim(),
      synonyms,
    });
    setEditingTarget(null);
    setNoteDraft("");
    setSynonymsDraft("");
  };

  const handleSaveMetricRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!metricKeyDraft.trim() || !metricDescDraft.trim()) return;
    const synonyms = metricSynDraft
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 5);
    await onUpsertNote({
      target_type: "metric",
      target_key: metricKeyDraft.trim(),
      description: metricDescDraft.trim(),
      synonyms,
    });
    setMetricKeyDraft("");
    setMetricDescDraft("");
    setMetricSynDraft("");
    setAddingMetric(false);
    setGlossaryOpen(true);
  };

  const normalizedQuery = searchQuery.trim().toLowerCase();

  const filteredTables = useMemo(() => {
    return profile.tables
      .map((table) => {
        const tableNote = getTableNote(table.name);
        const tableMatchesQuery =
          !normalizedQuery ||
          table.name.toLowerCase().includes(normalizedQuery) ||
          Boolean(tableNote?.description.toLowerCase().includes(normalizedQuery)) ||
          Boolean(tableNote?.synonyms.some((s) => s.toLowerCase().includes(normalizedQuery)));

        const matchedColumns = table.columns.filter((col) => {
          if (!matchesRoleFilter(col, table, roleFilter)) return false;
          if (!normalizedQuery) return true;
          if (tableMatchesQuery && roleFilter === "all") return true;
          const colNote = getColumnNote(table.name, col.name);
          return (
            col.name.toLowerCase().includes(normalizedQuery) ||
            col.data_type.toLowerCase().includes(normalizedQuery) ||
            col.sample_values.some((v) => String(v).toLowerCase().includes(normalizedQuery)) ||
            Boolean(colNote?.description.toLowerCase().includes(normalizedQuery)) ||
            Boolean(colNote?.synonyms.some((s) => s.toLowerCase().includes(normalizedQuery)))
          );
        });

        const showTable =
          matchedColumns.length > 0 || (roleFilter === "all" && normalizedQuery && tableMatchesQuery);
        return { table, matchedColumns, showTable };
      })
      .filter((entry) => entry.showTable);
  }, [profile.tables, normalizedQuery, roleFilter, notesByLookup]);

  const roleIcon = (role: ColumnRole) => {
    switch (role) {
      case "metric":
        return <Hash className="h-3 w-3 shrink-0 text-emerald-600" />;
      case "date":
        return <Calendar className="h-3 w-3 shrink-0 text-violet-600" />;
      case "id":
        return <KeyRound className="h-3 w-3 shrink-0 text-amber-600" />;
      case "text":
      default:
        return <Type className="h-3 w-3 shrink-0 text-sky-600" />;
    }
  };

  return (
    <div className="space-y-2.5">
      {/* Source Badge */}
      <div className="rounded-lg bg-slate-100/80 px-2.5 py-1.5 text-xs text-slate-600">
        <span className="font-medium text-slate-800">{profile.source_label}</span>{" "}
        <span className="text-slate-400">({profile.source_type})</span>
      </div>

      {/* Live Search */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
        <input
          type="text"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="Search tables, columns, values, notes..."
          className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-7 text-[11px] text-slate-800 placeholder:text-slate-400 focus:border-blue-500 focus:bg-white focus:outline-none"
        />
        {searchQuery && (
          <button
            type="button"
            onClick={() => setSearchQuery("")}
            aria-label="Clear schema search"
            className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-600"
          >
            <X className="h-3 w-3" />
          </button>
        )}
      </div>

      {/* Role Filter Chips */}
      <div className="flex flex-wrap gap-1">
        {FILTER_CHIPS.map((chip) => {
          const active = roleFilter === chip.id;
          return (
            <button
              key={chip.id}
              type="button"
              onClick={() => setRoleFilter(chip.id)}
              className={`rounded-full px-2 py-0.5 text-[10px] font-medium transition ${
                active
                  ? "bg-blue-600 text-white shadow-2xs"
                  : "border border-slate-200 bg-white text-slate-600 hover:border-blue-300 hover:text-blue-700"
              }`}
            >
              {chip.label}
            </button>
          );
        })}
      </div>

      {/* Table List */}
      {filteredTables.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-200 px-3 py-4 text-center text-[11px] text-slate-500">
          No tables or columns match this filter.
        </div>
      ) : (
        <div className="space-y-2">
          {filteredTables.map(({ table, matchedColumns }) => {
            const isOpen =
              normalizedQuery || roleFilter !== "all"
                ? true
                : (expandedTables[table.name] ?? true);
            const tableNote = getTableNote(table.name);
            const isEditingTable =
              editingTarget?.targetType === "table" &&
              editingTarget.targetKey.toLowerCase() === table.name.toLowerCase();

            return (
              <div
                key={table.name}
                className="overflow-hidden rounded-lg border border-slate-200 bg-white"
              >
                {/* Table Header Row */}
                <div className="flex items-center justify-between gap-1 bg-slate-50/80 px-2 py-1.5">
                  <button
                    type="button"
                    onClick={() =>
                      setExpandedTables((prev) => ({
                        ...prev,
                        [table.name]: !(prev[table.name] ?? true),
                      }))
                    }
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                  >
                    {isOpen ? (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                    )}
                    <Table2 className="h-3.5 w-3.5 shrink-0 text-blue-600" />
                    <span className="truncate font-mono text-xs font-semibold text-slate-800">
                      {table.name}
                    </span>
                    {tableNote && (
                      <span
                        title={`Table note: ${tableNote.description}`}
                        className="h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-500"
                      />
                    )}
                  </button>

                  <div className="flex shrink-0 items-center gap-1">
                    <span className="rounded bg-slate-200/70 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                      {table.row_count.toLocaleString()}
                    </span>
                    <button
                      type="button"
                      onClick={() => onPreviewTable(table.name)}
                      title={`Preview 10 rows of ${table.name}`}
                      aria-label={`Preview ${table.name}`}
                      className="rounded p-1 text-slate-500 transition hover:bg-blue-50 hover:text-blue-700"
                    >
                      <Eye className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => openNoteEditor("table", table.name)}
                      title={`Add/edit note for ${table.name}`}
                      aria-label={`Edit note for ${table.name}`}
                      className={`rounded p-1 transition ${
                        tableNote
                          ? "text-indigo-600 hover:bg-indigo-50"
                          : "text-slate-500 hover:bg-slate-200/70 hover:text-slate-700"
                      }`}
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                  </div>
                </div>

                {/* Inline Table Note Editor */}
                {isEditingTable && (
                  <form
                    onSubmit={(e) => void handleSaveInlineNote(e)}
                    className="space-y-1.5 border-t border-indigo-100 bg-indigo-50/50 px-2.5 py-2"
                  >
                    <input
                      type="text"
                      maxLength={240}
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      placeholder="Describe what this table represents..."
                      className="w-full rounded border border-indigo-200 bg-white px-2 py-1 text-[11px] text-slate-800 focus:border-indigo-500 focus:outline-none"
                    />
                    <div className="flex items-center justify-end gap-1.5">
                      {tableNote && (
                        <button
                          type="button"
                          disabled={glossarySaving}
                          onClick={() => {
                            void onDeleteNote(tableNote.target_key);
                            setEditingTarget(null);
                          }}
                          className="mr-auto text-[10px] font-medium text-rose-600 hover:underline"
                        >
                          Remove
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setEditingTarget(null)}
                        className="rounded px-2 py-0.5 text-[10px] font-medium text-slate-600 hover:bg-white"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={glossarySaving || !noteDraft.trim()}
                        className="rounded bg-indigo-600 px-2 py-0.5 text-[10px] font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                      >
                        Save Note
                      </button>
                    </div>
                  </form>
                )}

                {/* Column Rows */}
                {isOpen && (
                  <ul className="divide-y divide-slate-100">
                    {matchedColumns.map((col) => {
                      const colKey = `${table.name}.${col.name}`;
                      const isColExpanded = Boolean(expandedCols[colKey]);
                      const role = classifyColumnRole(col, table);
                      const colNote = getColumnNote(table.name, col.name);
                      const isEditingCol =
                        editingTarget?.targetType === "column" &&
                        editingTarget.targetKey.toLowerCase() === colKey.toLowerCase();

                      const nullBarColor =
                        col.null_pct === 0
                          ? "bg-emerald-500"
                          : col.null_pct <= 15
                            ? "bg-amber-500"
                            : "bg-rose-500";

                      return (
                        <li key={col.name} className="px-2.5 py-1.5">
                          <div className="group flex items-center justify-between gap-1.5">
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedCols((prev) => ({
                                  ...prev,
                                  [colKey]: !prev[colKey],
                                }))
                              }
                              className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                            >
                              {roleIcon(role)}
                              <span className="truncate font-mono text-[11px] text-slate-700">
                                {col.name}
                              </span>
                              {col.null_pct > 10 && (
                                <span
                                  title={`${col.null_pct}% nulls`}
                                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                                    col.null_pct > 15 ? "bg-rose-500" : "bg-amber-500"
                                  }`}
                                />
                              )}
                              {colNote && (
                                <span
                                  title={`Note: ${colNote.description}`}
                                  className="h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-500"
                                />
                              )}
                            </button>

                            <div className="flex shrink-0 items-center gap-1">
                              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[9px] text-slate-600">
                                {col.data_type}
                              </span>
                              <button
                                type="button"
                                onClick={() => triggerInsert(colKey, `col:${colKey}`)}
                                title={`Insert ${colKey} into prompt`}
                                aria-label={`Insert ${colKey}`}
                                className="rounded p-0.5 text-slate-400 opacity-0 transition hover:bg-blue-50 hover:text-blue-700 focus:opacity-100 group-hover:opacity-100"
                              >
                                {copiedKey === `col:${colKey}` ? (
                                  <Check className="h-3 w-3 text-emerald-600" />
                                ) : (
                                  <Plus className="h-3 w-3" />
                                )}
                              </button>
                              <button
                                type="button"
                                onClick={() => openNoteEditor("column", colKey)}
                                title={`Add/edit note for ${colKey}`}
                                aria-label={`Edit note for ${colKey}`}
                                className={`rounded p-0.5 transition focus:opacity-100 ${
                                  colNote
                                    ? "text-indigo-600 opacity-100 hover:bg-indigo-50"
                                    : "text-slate-400 opacity-0 hover:bg-slate-100 hover:text-slate-700 group-hover:opacity-100"
                                }`}
                              >
                                <Pencil className="h-2.5 w-2.5" />
                              </button>
                            </div>
                          </div>

                          {/* Expandable Column Stats Drawer */}
                          {isColExpanded && (
                            <div className="mt-2 space-y-2 rounded-lg border border-slate-100 bg-slate-50/80 p-2 text-[10px]">
                              {/* Null-percentage bar */}
                              <div>
                                <div className="mb-1 flex items-center justify-between text-slate-500">
                                  <span>Nulls: {col.null_pct}% ({col.null_count})</span>
                                  <span className="font-medium text-slate-700">
                                    {formatCardinality(col, table)}
                                  </span>
                                </div>
                                <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                                  <div
                                    className={`h-full transition-all ${nullBarColor}`}
                                    style={{ width: `${Math.max(col.null_pct, col.null_pct > 0 ? 4 : 100)}%`, opacity: col.null_pct === 0 ? 0.35 : 1 }}
                                  />
                                </div>
                              </div>

                              {/* Min-Max range */}
                              {(col.min_value != null || col.max_value != null) && (
                                <div className="truncate font-mono text-slate-600">
                                  Range: {String(col.min_value)} .. {String(col.max_value)}
                                </div>
                              )}

                              {/* Top 5 sample value pills */}
                              {col.sample_values.length > 0 && (
                                <div className="space-y-1">
                                  <p className="text-[9px] font-semibold uppercase tracking-wide text-slate-400">
                                    Top samples (click to insert)
                                  </p>
                                  <div className="flex flex-wrap gap-1">
                                    {col.sample_values.slice(0, 5).map((val, idx) => {
                                      const token = formatSampleToken(val);
                                      const pillKey = `val:${colKey}:${idx}`;
                                      return (
                                        <button
                                          key={idx}
                                          type="button"
                                          onClick={() => triggerInsert(token, pillKey)}
                                          className="inline-flex max-w-[160px] items-center gap-1 truncate rounded border border-slate-200 bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-700 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700"
                                        >
                                          {copiedKey === pillKey && (
                                            <Check className="h-2.5 w-2.5 shrink-0 text-emerald-600" />
                                          )}
                                          <span className="truncate">{String(val)}</span>
                                        </button>
                                      );
                                    })}
                                  </div>
                                </div>
                              )}

                              {/* Active semantic note preview */}
                              {colNote && (
                                <div className="rounded border border-indigo-200 bg-indigo-50/70 p-1.5 text-indigo-950">
                                  <div className="flex items-start justify-between gap-1">
                                    <p className="text-[10px] leading-snug">{colNote.description}</p>
                                    <div className="flex shrink-0 items-center gap-1">
                                      <button
                                        type="button"
                                        onClick={() => openNoteEditor("column", colKey)}
                                        className="text-[10px] font-medium text-indigo-700 hover:underline"
                                      >
                                        Edit
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => void onDeleteNote(colNote.target_key)}
                                        className="text-[10px] font-medium text-rose-600 hover:underline"
                                      >
                                        Del
                                      </button>
                                    </div>
                                  </div>
                                  {colNote.synonyms.length > 0 && (
                                    <p className="mt-0.5 text-[9px] text-indigo-700">
                                      Synonyms: {colNote.synonyms.join(", ")}
                                    </p>
                                  )}
                                </div>
                              )}
                            </div>
                          )}

                          {/* Inline Column Note Editor */}
                          {isEditingCol && (
                            <form
                              onSubmit={(e) => void handleSaveInlineNote(e)}
                              className="mt-1.5 space-y-1.5 rounded-lg border border-indigo-200 bg-indigo-50/50 p-2"
                            >
                              <input
                                type="text"
                                maxLength={240}
                                value={noteDraft}
                                onChange={(e) => setNoteDraft(e.target.value)}
                                placeholder="Column meaning or filter rule..."
                                className="w-full rounded border border-indigo-200 bg-white px-2 py-1 text-[11px] text-slate-800 focus:border-indigo-500 focus:outline-none"
                              />
                              <input
                                type="text"
                                value={synonymsDraft}
                                onChange={(e) => setSynonymsDraft(e.target.value)}
                                placeholder="Synonyms (comma-separated, max 5)"
                                className="w-full rounded border border-indigo-200 bg-white px-2 py-1 text-[10px] text-slate-700 focus:border-indigo-500 focus:outline-none"
                              />
                              <div className="flex items-center justify-end gap-1.5">
                                {colNote && (
                                  <button
                                    type="button"
                                    disabled={glossarySaving}
                                    onClick={() => {
                                      void onDeleteNote(colNote.target_key);
                                      setEditingTarget(null);
                                    }}
                                    className="mr-auto text-[10px] font-medium text-rose-600 hover:underline"
                                  >
                                    Remove
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => setEditingTarget(null)}
                                  className="rounded px-2 py-0.5 text-[10px] font-medium text-slate-600 hover:bg-white"
                                >
                                  Cancel
                                </button>
                                <button
                                  type="submit"
                                  disabled={glossarySaving || !noteDraft.trim()}
                                  className="rounded bg-indigo-600 px-2 py-0.5 text-[10px] font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                                >
                                  Save
                                </button>
                              </div>
                            </form>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Collapsible Business Glossary */}
      <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
        <button
          type="button"
          onClick={() => setGlossaryOpen((prev) => !prev)}
          className="flex w-full items-center justify-between bg-slate-50/80 px-2.5 py-2 text-left hover:bg-slate-100/70"
        >
          <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
            <BookOpen className="h-3.5 w-3.5 text-indigo-600" />
            Business Glossary ({glossaryNotes.length})
          </span>
          {glossaryOpen ? (
            <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
          )}
        </button>

        {glossaryOpen && (
          <div className="space-y-2 border-t border-slate-100 p-2.5">
            <p className="text-[10px] leading-snug text-slate-500">
              Injected directly into SQL generation context (0 extra LLM calls to save).
            </p>

            {glossaryError && (
              <p className="rounded bg-rose-50 px-2 py-1 text-[10px] text-rose-700">
                {glossaryError}
              </p>
            )}

            {glossaryNotes.length > 0 && (
              <ul className="space-y-1.5">
                {glossaryNotes.map((note) => (
                  <li
                    key={`${note.target_type}:${note.target_key}`}
                    className="rounded-md border border-slate-100 bg-slate-50/70 p-2 text-[10px]"
                  >
                    <div className="flex items-center justify-between gap-1">
                      <div className="flex min-w-0 items-center gap-1">
                        <span className="rounded bg-indigo-100 px-1 py-0.5 text-[9px] font-semibold uppercase text-indigo-700">
                          {note.target_type}
                        </span>
                        <span className="truncate font-mono font-semibold text-slate-800">
                          {note.target_key}
                        </span>
                      </div>
                      <button
                        type="button"
                        disabled={glossarySaving}
                        onClick={() => void onDeleteNote(note.target_key)}
                        aria-label={`Delete glossary note ${note.target_key}`}
                        className="rounded p-0.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                    <p className="mt-1 text-slate-600">{note.description}</p>
                    {note.synonyms.length > 0 && (
                      <p className="mt-0.5 text-[9px] text-slate-400">
                        Synonyms: {note.synonyms.join(", ")}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}

            {addingMetric ? (
              <form onSubmit={(e) => void handleSaveMetricRule(e)} className="space-y-1.5">
                <input
                  type="text"
                  maxLength={120}
                  value={metricKeyDraft}
                  onChange={(e) => setMetricKeyDraft(e.target.value)}
                  placeholder="Rule name (e.g., net_mrr)"
                  className="w-full rounded border border-slate-300 px-2 py-1 font-mono text-[11px] text-slate-800 focus:border-indigo-500 focus:outline-none"
                />
                <input
                  type="text"
                  maxLength={240}
                  value={metricDescDraft}
                  onChange={(e) => setMetricDescDraft(e.target.value)}
                  placeholder="Definition (e.g., SUM(mrr_usd) WHERE status = 'Active')"
                  className="w-full rounded border border-slate-300 px-2 py-1 text-[11px] text-slate-800 focus:border-indigo-500 focus:outline-none"
                />
                <input
                  type="text"
                  value={metricSynDraft}
                  onChange={(e) => setMetricSynDraft(e.target.value)}
                  placeholder="Synonyms (optional, comma-separated)"
                  className="w-full rounded border border-slate-300 px-2 py-1 text-[10px] text-slate-700 focus:border-indigo-500 focus:outline-none"
                />
                <div className="flex justify-end gap-1.5">
                  <button
                    type="button"
                    onClick={() => setAddingMetric(false)}
                    className="rounded px-2 py-1 text-[10px] font-medium text-slate-600 hover:bg-slate-100"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={glossarySaving || !metricKeyDraft.trim() || !metricDescDraft.trim()}
                    className="rounded bg-indigo-600 px-2.5 py-1 text-[10px] font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                  >
                    Save Rule
                  </button>
                </div>
              </form>
            ) : (
              <button
                type="button"
                onClick={() => setAddingMetric(true)}
                className="flex w-full items-center justify-center gap-1 rounded-md border border-dashed border-indigo-300 bg-indigo-50/40 px-2 py-1.5 text-[11px] font-medium text-indigo-700 transition hover:bg-indigo-50"
              >
                <Plus className="h-3 w-3" />
                Add Metric Rule
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
