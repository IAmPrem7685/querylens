import { useEffect, useRef, useState } from "react";
import { ChevronDown, Filter, Loader2, X, Zap } from "lucide-react";
import type { ActiveFilter, FilterDefinition } from "../types";

interface FilterBarProps {
  filters: FilterDefinition[];
  activeFilters: ActiveFilter[];
  filtering: boolean;
  telemetry: { elapsedMs: number; refreshedCount: number } | null;
  onUpdateFilters: (nextFilters: ActiveFilter[]) => Promise<void>;
}

export function FilterBar({
  filters,
  activeFilters,
  filtering,
  telemetry,
  onUpdateFilters,
}: FilterBarProps) {
  const [openDropdownId, setOpenDropdownId] = useState<string | null>(null);
  const openDropdownRef = useRef<HTMLDivElement | null>(null);
  const [rangeDrafts, setRangeDrafts] = useState<
    Record<string, { min_val: string; max_val: string }>
  >({});
  const rangeDebounceRef = useRef<Record<string, number>>({});

  useEffect(() => {
    return () => {
      for (const timerId of Object.values(rangeDebounceRef.current)) {
        window.clearTimeout(timerId);
      }
    };
  }, []);

  useEffect(() => {
    // Sync cleared external activeFilters back into local range drafts.
    setRangeDrafts((prev) => {
      const next: Record<string, { min_val: string; max_val: string }> = {};
      for (const def of filters) {
        if (def.filter_type === "categorical") continue;
        const active = activeFilters.find(
          (f) =>
            f.source === "global" &&
            f.table.toLowerCase() === def.table.toLowerCase() &&
            f.column.toLowerCase() === def.column.toLowerCase()
        );
        if (active) {
          next[def.id] = {
            min_val: active.min_val != null ? String(active.min_val) : "",
            max_val: active.max_val != null ? String(active.max_val) : "",
          };
        } else if (prev[def.id] && (prev[def.id].min_val || prev[def.id].max_val)) {
          // Keep empty when cleared externally.
          next[def.id] = { min_val: "", max_val: "" };
        }
      }
      return next;
    });
  }, [activeFilters, filters]);

  useEffect(() => {
    if (!openDropdownId) return;

    const handlePointerDown = (event: MouseEvent) => {
      if (
        openDropdownRef.current &&
        !openDropdownRef.current.contains(event.target as Node)
      ) {
        setOpenDropdownId(null);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpenDropdownId(null);
      }
    };

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [openDropdownId]);

  if (filters.length === 0 && activeFilters.length === 0) return null;

  const findGlobalFilter = (def: FilterDefinition) =>
    activeFilters.find(
      (f) =>
        f.source === "global" &&
        f.table.toLowerCase() === def.table.toLowerCase() &&
        f.column.toLowerCase() === def.column.toLowerCase()
    );

  const upsertGlobalFilter = (def: FilterDefinition, next: ActiveFilter | null) => {
    const others = activeFilters.filter(
      (f) =>
        !(
          f.source === "global" &&
          f.table.toLowerCase() === def.table.toLowerCase() &&
          f.column.toLowerCase() === def.column.toLowerCase()
        )
    );
    void onUpdateFilters(next ? [...others, next] : others);
  };

  const toggleCategoricalOption = (def: FilterDefinition, option: unknown) => {
    const existing = findGlobalFilter(def);
    const currentVals = existing?.values ?? [];
    const exists = currentVals.some((v) => String(v) === String(option));
    const nextVals = exists
      ? currentVals.filter((v) => String(v) !== String(option))
      : [...currentVals, option];
    if (nextVals.length === 0) {
      upsertGlobalFilter(def, null);
    } else {
      upsertGlobalFilter(def, {
        table: def.table,
        column: def.column,
        filter_type: "categorical",
        values: nextVals,
        source: "global",
      });
    }
  };

  const updateRangeFilter = (
    def: FilterDefinition,
    bound: "min_val" | "max_val",
    value: string
  ) => {
    const existing = findGlobalFilter(def);
    const currentDraft = rangeDrafts[def.id] ?? {
      min_val: existing?.min_val != null ? String(existing.min_val) : "",
      max_val: existing?.max_val != null ? String(existing.max_val) : "",
    };
    const nextMin = bound === "min_val" ? value : currentDraft.min_val;
    const nextMax = bound === "max_val" ? value : currentDraft.max_val;
    setRangeDrafts((prev) => ({
      ...prev,
      [def.id]: { min_val: nextMin, max_val: nextMax },
    }));

    const existingTimer = rangeDebounceRef.current[def.id];
    if (existingTimer) {
      window.clearTimeout(existingTimer);
    }

    rangeDebounceRef.current[def.id] = window.setTimeout(() => {
      delete rangeDebounceRef.current[def.id];
      const trimmedMin = nextMin.trim() || null;
      const trimmedMax = nextMax.trim() || null;
      if (!trimmedMin && !trimmedMax) {
        upsertGlobalFilter(def, null);
      } else {
        upsertGlobalFilter(def, {
          table: def.table,
          column: def.column,
          filter_type: def.filter_type,
          values: [],
          min_val: trimmedMin,
          max_val: trimmedMax,
          source: "global",
        });
      }
    }, 220);
  };

  const crossFilters = activeFilters.filter((f) => f.source === "cross_filter");

  const removeCrossFilter = (target: ActiveFilter) => {
    const next = activeFilters.filter(
      (f) =>
        !(
          f.source === "cross_filter" &&
          f.table === target.table &&
          f.column === target.column
        )
    );
    void onUpdateFilters(next);
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 shadow-2xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-600">
            <Filter className="h-3.5 w-3.5 text-blue-600" />
            Filters
          </div>

          {filters.map((def) => {
            const active = findGlobalFilter(def);

            if (def.filter_type === "categorical") {
              const selectedCount = active?.values.length ?? 0;
              const isOpen = openDropdownId === def.id;
              return (
                <div
                  key={def.id}
                  ref={isOpen ? openDropdownRef : null}
                  className="relative"
                >
                  <button
                    type="button"
                    onClick={() => setOpenDropdownId(isOpen ? null : def.id)}
                    className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                      selectedCount > 0
                        ? "border-blue-300 bg-blue-50 text-blue-700"
                        : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                    }`}
                  >
                    <span>{def.label}</span>
                    {selectedCount > 0 && (
                      <span className="rounded-full bg-blue-600 px-1.5 text-[10px] text-white">
                        {selectedCount}
                      </span>
                    )}
                    <ChevronDown className="h-3 w-3 opacity-60" />
                  </button>

                  {isOpen && (
                    <div className="absolute left-0 top-full z-30 mt-1.5 w-52 rounded-xl border border-slate-200 bg-white p-2 shadow-lg">
                      <div className="mb-1 flex items-center justify-between px-1">
                        <span className="text-[11px] font-semibold text-slate-500">
                          {def.table}.{def.column}
                        </span>
                        {selectedCount > 0 && (
                          <button
                            type="button"
                            onClick={() => upsertGlobalFilter(def, null)}
                            className="text-[10px] font-medium text-blue-600 hover:underline"
                          >
                            Reset
                          </button>
                        )}
                      </div>
                      <div className="max-h-48 space-y-0.5 overflow-y-auto">
                        {def.options.map((opt) => {
                          const checked =
                            active?.values.some((v) => String(v) === String(opt)) ?? false;
                          return (
                            <label
                              key={String(opt)}
                              className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                            >
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => toggleCategoricalOption(def, opt)}
                                className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                              />
                              <span className="truncate">{String(opt)}</span>
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              );
            }

            if (def.filter_type === "date_range") {
              const draft = rangeDrafts[def.id];
              const minDisplay =
                draft?.min_val ?? (active?.min_val ? String(active.min_val) : "");
              const maxDisplay =
                draft?.max_val ?? (active?.max_val ? String(active.max_val) : "");
              return (
                <div
                  key={def.id}
                  className="flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs"
                >
                  <span className="font-medium text-slate-600">{def.label}:</span>
                  <input
                    type="date"
                    value={minDisplay}
                    min={def.min_val ? String(def.min_val) : undefined}
                    max={def.max_val ? String(def.max_val) : undefined}
                    onChange={(e) => updateRangeFilter(def, "min_val", e.target.value)}
                    className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-700"
                  />
                  <span className="text-slate-400">–</span>
                  <input
                    type="date"
                    value={maxDisplay}
                    min={def.min_val ? String(def.min_val) : undefined}
                    max={def.max_val ? String(def.max_val) : undefined}
                    onChange={(e) => updateRangeFilter(def, "max_val", e.target.value)}
                    className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-700"
                  />
                </div>
              );
            }

            const numDraft = rangeDrafts[def.id];
            const numMinDisplay =
              numDraft?.min_val ?? (active?.min_val != null ? String(active.min_val) : "");
            const numMaxDisplay =
              numDraft?.max_val ?? (active?.max_val != null ? String(active.max_val) : "");
            return (
              <div
                key={def.id}
                className="flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs"
              >
                <span className="font-medium text-slate-600">{def.label}:</span>
                <input
                  type="number"
                  placeholder={def.min_val != null ? String(def.min_val) : "Min"}
                  value={numMinDisplay}
                  onChange={(e) => updateRangeFilter(def, "min_val", e.target.value)}
                  className="w-20 rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-700"
                />
                <span className="text-slate-400">–</span>
                <input
                  type="number"
                  placeholder={def.max_val != null ? String(def.max_val) : "Max"}
                  value={numMaxDisplay}
                  onChange={(e) => updateRangeFilter(def, "max_val", e.target.value)}
                  className="w-20 rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-700"
                />
              </div>
            );
          })}

          {activeFilters.length > 0 && (
            <button
              type="button"
              onClick={() => void onUpdateFilters([])}
              className="rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-100"
            >
              Clear All
            </button>
          )}
        </div>

        <div className="flex items-center gap-2">
          {filtering && <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-600" />}
          {telemetry && (
            <span className="flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700">
              <Zap className="h-3 w-3" />
              Refreshed {telemetry.refreshedCount} in {telemetry.elapsedMs.toFixed(1)} ms · 0 LLM tokens
            </span>
          )}
        </div>
      </div>

      {crossFilters.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-slate-100 pt-2">
          <span className="text-[11px] font-medium text-slate-500">Cross-filters:</span>
          {crossFilters.map((cf) => (
            <span
              key={`${cf.table}.${cf.column}`}
              className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-medium text-indigo-700"
            >
              {cf.column} = {cf.values.map(String).join(", ")}
              <button
                type="button"
                onClick={() => removeCrossFilter(cf)}
                className="rounded-full p-0.5 hover:bg-indigo-100"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
