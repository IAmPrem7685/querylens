import { useEffect, useRef, useState } from "react";
import {
  LayoutDashboard,
  Loader2,
  Send,
  Sparkles,
  Square,
  Wand2,
} from "lucide-react";
import {
  applyDashboardFilter,
  deepDiveDashboardWidget,
  explainDashboardPoint,
  rechartDashboardWidget,
  streamDashboardAuto,
  streamDashboardEdit,
  streamDashboardGenerate,
} from "../api/client";
import type {
  ActiveFilter,
  ChartType,
  DashboardManifest,
  DashboardPersona,
  DashboardWidget,
  DatabaseProfile,
  QueryResultPayload,
  SpikeExplanation,
} from "../types";
import { DashboardGrid } from "./DashboardGrid";
import { ExplainDrawer } from "./ExplainDrawer";
import { FilterBar } from "./FilterBar";

const PERSONA_OPTIONS: { value: DashboardPersona; label: string }[] = [
  { value: "executive", label: "Executive" },
  { value: "product", label: "Product" },
  { value: "operations", label: "Operations" },
];

interface DashboardViewProps {
  sessionId: string | null;
  profile: DatabaseProfile | null;
  manifest: DashboardManifest | null;
  insertTokenRequest?: { id: number; token: string } | null;
  onManifestChange: (manifest: DashboardManifest | null) => void;
  onDeepDiveToExplorer: (prompt: string, result: QueryResultPayload) => void;
}

export function DashboardView({
  sessionId,
  profile,
  manifest,
  insertTokenRequest,
  onManifestChange,
  onDeepDiveToExplorer,
}: DashboardViewProps) {
  const [persona, setPersona] = useState<DashboardPersona>("executive");
  const [promptInput, setPromptInput] = useState("");
  const [editInput, setEditInput] = useState("");
  const [activePromptTarget, setActivePromptTarget] = useState<"generate" | "edit">("generate");
  const [streaming, setStreaming] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const promptInputRef = useRef<HTMLInputElement | null>(null);
  const editInputRef = useRef<HTMLInputElement | null>(null);
  const lastConsumedTokenIdRef = useRef<number | null>(null);
  const hasManifest = Boolean(manifest);

  useEffect(() => {
    if (
      !insertTokenRequest?.token ||
      !sessionId ||
      lastConsumedTokenIdRef.current === insertTokenRequest.id
    ) {
      return;
    }
    lastConsumedTokenIdRef.current = insertTokenRequest.id;
    const appendToken = (prev: string) => {
      const prefix = prev ? (/\s$/.test(prev) ? prev : `${prev} `) : "";
      return `${prefix}${insertTokenRequest.token}`;
    };
    const useEditBox = hasManifest && activePromptTarget === "edit";
    if (useEditBox) {
      setEditInput(appendToken);
      window.requestAnimationFrame(() => editInputRef.current?.focus());
    } else {
      setPromptInput(appendToken);
      window.requestAnimationFrame(() => promptInputRef.current?.focus());
    }
  }, [insertTokenRequest, sessionId, hasManifest, activePromptTarget]);

  useEffect(() => {
    setActivePromptTarget(hasManifest ? "edit" : "generate");
  }, [hasManifest]);

  const [filtering, setFiltering] = useState(false);
  const [filterTelemetry, setFilterTelemetry] = useState<{
    elapsedMs: number;
    refreshedCount: number;
  } | null>(null);

  const [explainOpen, setExplainOpen] = useState(false);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);
  const [explanation, setExplanation] = useState<SpikeExplanation | null>(null);
  const [explainWidgetTitle, setExplainWidgetTitle] = useState<string | undefined>(undefined);

  const abortRef = useRef<AbortController | null>(null);
  const filterAbortRef = useRef<AbortController | null>(null);
  const manifestRef = useRef<DashboardManifest | null>(manifest);
  manifestRef.current = manifest;

  const setAndTrackManifest = (next: DashboardManifest | null) => {
    manifestRef.current = next;
    onManifestChange(next);
  };

  const makeStreamHandlers = () => ({
    onPlanReady: ({
      title,
      description,
      planned_widgets,
    }: {
      title: string;
      description: string;
      planned_widgets: Array<{
        id: string;
        title: string;
        kind: "kpi" | "chart";
        col_span: 3 | 4 | 6 | 12;
      }>;
    }) => {
      setStatusMessage(`Building ${planned_widgets.length} widgets in parallel...`);
      const placeholders: DashboardWidget[] = planned_widgets.map((wp) => ({
        id: wp.id,
        title: wp.title,
        kind: wp.kind,
        col_span: wp.col_span,
        bound_tables: [],
        result_columns: [],
        result_rows: [],
        row_count: 0,
        retry_count: 0,
        loading: true,
      }));
      setAndTrackManifest({
        dashboard_id: "streaming",
        title,
        description,
        persona,
        filters: [],
        active_filters: [],
        widgets: placeholders,
      });
    },
    onPatchClassified: (patch: { action: string }) => {
      setStatusMessage(`Applying surgical edit (${patch.action.replace("_", " ")})...`);
    },
    onWidgetStarted: ({
      id,
      title,
      kind,
      col_span,
    }: {
      id: string;
      title: string;
      kind: "kpi" | "chart";
      col_span: 3 | 4 | 6 | 12;
    }) => {
      const cur = manifestRef.current;
      if (!cur) return;
      const exists = cur.widgets.some((w) => w.id === id);
      if (exists) {
        setAndTrackManifest({
          ...cur,
          widgets: cur.widgets.map((w) => (w.id === id ? { ...w, loading: true } : w)),
        });
      } else {
        setAndTrackManifest({
          ...cur,
          widgets: [
            ...cur.widgets,
            {
              id,
              title,
              kind,
              col_span,
              bound_tables: [],
              result_columns: [],
              result_rows: [],
              row_count: 0,
              retry_count: 0,
              loading: true,
            },
          ],
        });
      }
    },
    onWidgetReady: (widget: DashboardWidget) => {
      const cur = manifestRef.current;
      if (!cur) return;
      const exists = cur.widgets.some((w) => w.id === widget.id);
      const nextWidgets = exists
        ? cur.widgets.map((w) => (w.id === widget.id ? { ...widget, loading: false } : w))
        : [...cur.widgets, { ...widget, loading: false }];
      setAndTrackManifest({ ...cur, widgets: nextWidgets });
    },
    onWidgetFailed: ({
      id,
      error,
      retry_count,
    }: {
      id: string;
      error: string;
      retry_count: number;
    }) => {
      const cur = manifestRef.current;
      if (!cur) return;
      setAndTrackManifest({
        ...cur,
        widgets: cur.widgets.map((w) =>
          w.id === id ? { ...w, loading: false, error, retry_count } : w
        ),
      });
    },
    onWidgetRemoved: ({ target_widget_id }: { target_widget_id: string }) => {
      const cur = manifestRef.current;
      if (!cur) return;
      setAndTrackManifest({
        ...cur,
        widgets: cur.widgets.filter((w) => w.id !== target_widget_id),
      });
    },
    onDashboardReady: (finalManifest: DashboardManifest) => {
      setAndTrackManifest(finalManifest);
      setStatusMessage(null);
    },
    onError: ({ message }: { message: string }) => {
      setErrorMessage(message);
      setStatusMessage(null);
    },
  });

  const runStream = async (runner: (signal: AbortSignal) => Promise<void>) => {
    if (!sessionId || streaming) return;
    setErrorMessage(null);
    setFilterTelemetry(null);
    setStreaming(true);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await runner(controller.signal);
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setErrorMessage(err instanceof Error ? err.message : "Dashboard stream failed.");
      }
    } finally {
      setStreaming(false);
      setStatusMessage(null);
      abortRef.current = null;
    }
  };

  const handleAutoGenerate = async () => {
    if (!sessionId) return;
    setStatusMessage("Planning dashboard widgets...");
    await runStream((signal) =>
      streamDashboardAuto(sessionId, persona, makeStreamHandlers(), signal)
    );
  };

  const handlePromptGenerate = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = promptInput.trim();
    if (!sessionId || !trimmed) return;
    setPromptInput("");
    setStatusMessage("Planning custom dashboard...");
    await runStream((signal) =>
      streamDashboardGenerate(sessionId, trimmed, persona, makeStreamHandlers(), signal)
    );
  };

  const handleSurgicalEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = editInput.trim();
    if (!sessionId || !trimmed || !manifest) return;
    setEditInput("");
    setStatusMessage("Classifying surgical edit...");
    await runStream((signal) =>
      streamDashboardEdit(sessionId, trimmed, makeStreamHandlers(), signal)
    );
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
    setStreaming(false);
    setStatusMessage(null);
  };

  const handleUpdateFilters = async (nextFilters: ActiveFilter[]) => {
    if (!sessionId || !manifest) return;
    filterAbortRef.current?.abort();
    const controller = new AbortController();
    filterAbortRef.current = controller;
    setFiltering(true);
    setErrorMessage(null);
    try {
      const res = await applyDashboardFilter(sessionId, nextFilters, controller.signal);
      setAndTrackManifest(res.manifest);
      setFilterTelemetry({
        elapsedMs: res.elapsed_ms,
        refreshedCount: res.refreshed_widget_ids.length,
      });
    } catch (err) {
      if ((err as Error).name === "AbortError") return;
      setErrorMessage(err instanceof Error ? err.message : "Filter refresh failed.");
    } finally {
      if (filterAbortRef.current === controller) {
        setFiltering(false);
        filterAbortRef.current = null;
      }
    }
  };

  const resolveColumnTable = (widget: DashboardWidget, colName: string): string | null => {
    if (!profile) return widget.bound_tables[0] ?? null;
    const targetCol = colName.toLowerCase();
    // Prefer tables actually bound to this widget.
    for (const boundTbl of widget.bound_tables) {
      const tbl = profile.tables.find((t) => t.name.toLowerCase() === boundTbl.toLowerCase());
      if (tbl?.columns.some((c) => c.name.toLowerCase() === targetCol)) {
        return tbl.name;
      }
    }
    for (const tbl of profile.tables) {
      if (tbl.columns.some((c) => c.name.toLowerCase() === targetCol)) {
        return tbl.name;
      }
    }
    return null;
  };

  const handleCrossFilterPoint = (widget: DashboardWidget, clickedValue: string) => {
    if (!manifest) return;
    const xCol = widget.chart_spec?.x_column;
    if (!xCol) return;
    const tblName = resolveColumnTable(widget, xCol);
    if (!tblName) return;

    const existing = manifest.active_filters.find(
      (f) =>
        f.source === "cross_filter" &&
        f.table.toLowerCase() === tblName.toLowerCase() &&
        f.column.toLowerCase() === xCol.toLowerCase()
    );
    const others = manifest.active_filters.filter(
      (f) =>
        !(
          f.source === "cross_filter" &&
          f.table.toLowerCase() === tblName.toLowerCase() &&
          f.column.toLowerCase() === xCol.toLowerCase()
        )
    );

    const sameSingleValue =
      existing && existing.values.length === 1 && String(existing.values[0]) === clickedValue;
    const nextFilters: ActiveFilter[] = sameSingleValue
      ? others
      : [
          ...others,
          {
            table: tblName,
            column: xCol,
            filter_type: "categorical",
            values: [clickedValue],
            source: "cross_filter",
          },
        ];

    void handleUpdateFilters(nextFilters);
  };

  const handleExplainPoint = async (widget: DashboardWidget, clickedValue: string) => {
    if (!sessionId) return;
    setExplainWidgetTitle(widget.title);
    setExplainOpen(true);
    setExplainLoading(true);
    setExplainError(null);
    setExplanation(null);
    try {
      const res = await explainDashboardPoint(
        sessionId,
        widget.id,
        clickedValue,
        widget.chart_spec?.x_column ?? undefined,
        widget.chart_spec?.y_columns?.[0]
      );
      setExplanation(res);
    } catch (err) {
      setExplainError(err instanceof Error ? err.message : "Failed to explain point.");
    } finally {
      setExplainLoading(false);
    }
  };

  const handleMoveWidget = (widgetId: string, dir: -1 | 1) => {
    if (!manifest) return;
    const idx = manifest.widgets.findIndex((w) => w.id === widgetId);
    const swapIdx = idx + dir;
    if (idx < 0 || swapIdx < 0 || swapIdx >= manifest.widgets.length) return;
    const next = [...manifest.widgets];
    [next[idx], next[swapIdx]] = [next[swapIdx], next[idx]];
    setAndTrackManifest({ ...manifest, widgets: next });
  };

  const handleRemoveWidget = (widgetId: string) => {
    if (!manifest) return;
    setAndTrackManifest({
      ...manifest,
      widgets: manifest.widgets.filter((w) => w.id !== widgetId),
    });
  };

  const handleRechartWidget = async (widgetId: string, chartType: ChartType) => {
    if (!sessionId) return;
    const res = await rechartDashboardWidget(sessionId, widgetId, chartType);
    setAndTrackManifest(res.manifest);
  };

  const handleDeepDiveWidget = async (widgetId: string) => {
    if (!sessionId) return;
    const res = await deepDiveDashboardWidget(sessionId, widgetId);
    onDeepDiveToExplorer(res.prompt, res.result);
  };

  if (!sessionId) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white/70 p-8 text-center">
        <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-600">
          <LayoutDashboard className="h-6 w-6" />
        </div>
        <h2 className="text-sm font-semibold text-slate-800">Dashboard Studio</h2>
        <p className="mt-1 max-w-md text-xs text-slate-500">
          Load a sample dataset or upload a file on the left to auto-generate an interactive
          multi-widget dashboard with Zero-LLM filtering.
        </p>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
      {/* Studio Control Bar */}
      <div className="rounded-2xl border border-slate-200 bg-white p-3.5 shadow-2xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center rounded-lg border border-slate-200 bg-slate-50 p-0.5">
              {PERSONA_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  disabled={streaming}
                  onClick={() => setPersona(opt.value)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    persona === opt.value
                      ? "bg-white text-indigo-700 shadow-2xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              disabled={streaming}
              onClick={() => void handleAutoGenerate()}
              className="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white shadow-2xs transition hover:bg-indigo-700 disabled:opacity-50"
            >
              <Wand2 className="h-3.5 w-3.5" />
              Auto-Generate Dashboard
            </button>
          </div>

          <form onSubmit={handlePromptGenerate} className="flex min-w-[260px] flex-1 items-center gap-2">
            <input
              ref={promptInputRef}
              type="text"
              value={promptInput}
              disabled={streaming}
              onFocus={() => setActivePromptTarget("generate")}
              onChange={(e) => setPromptInput(e.target.value)}
              placeholder="Or describe a dashboard (e.g., 'Q3 regional revenue and targets')..."
              className="flex-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none"
            />
            {streaming ? (
              <button
                type="button"
                onClick={handleStopStream}
                className="flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-rose-700"
              >
                <Square className="h-3 w-3 fill-current" />
                Stop
              </button>
            ) : (
              <button
                type="submit"
                disabled={!promptInput.trim()}
                className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
              >
                <Send className="h-3.5 w-3.5" />
                Generate
              </button>
            )}
          </form>
        </div>

        {(statusMessage || errorMessage) && (
          <div className="mt-2.5 flex items-center gap-2">
            {statusMessage && (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {statusMessage}
              </span>
            )}
            {errorMessage && (
              <span className="rounded-lg bg-rose-50 px-3 py-1.5 text-xs text-rose-700">
                {errorMessage}
              </span>
            )}
          </div>
        )}
      </div>

      {/* Active Dashboard Content */}
      {!manifest ? (
        <div className="flex flex-1 flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white/60 p-8 text-center">
          <Sparkles className="mb-2 h-8 w-8 text-indigo-500" />
          <h3 className="text-sm font-semibold text-slate-800">
            Ready to build your {persona} dashboard
          </h3>
          <p className="mt-1 max-w-md text-xs text-slate-500">
            Click <strong>Auto-Generate Dashboard</strong> to fan out 3 KPIs + 3–4 complementary
            charts in parallel, or pin charts from Deep-Dive Explorer.
          </p>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
          {/* Manifest Title + Surgical Edit Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-2.5">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">{manifest.title}</h2>
              {manifest.description && (
                <p className="text-[11px] text-slate-500">{manifest.description}</p>
              )}
            </div>
            <form onSubmit={handleSurgicalEdit} className="flex min-w-[260px] flex-1 max-w-md items-center gap-2">
              <input
                ref={editInputRef}
                type="text"
                value={editInput}
                disabled={streaming}
                onFocus={() => setActivePromptTarget("edit")}
                onChange={(e) => setEditInput(e.target.value)}
                placeholder="Surgical edit (e.g., 'Add a KPI for average order value')..."
                className="flex-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none"
              />
              <button
                type="submit"
                disabled={streaming || !editInput.trim()}
                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
              >
                Edit
              </button>
            </form>
          </div>

          <FilterBar
            filters={manifest.filters}
            activeFilters={manifest.active_filters}
            filtering={filtering}
            telemetry={filterTelemetry}
            onUpdateFilters={handleUpdateFilters}
          />

          <DashboardGrid
            widgets={manifest.widgets}
            onMoveWidget={handleMoveWidget}
            onRemoveWidget={handleRemoveWidget}
            onRechartWidget={handleRechartWidget}
            onDeepDiveWidget={handleDeepDiveWidget}
            onCrossFilterPoint={handleCrossFilterPoint}
            onExplainPoint={(w, val) => void handleExplainPoint(w, val)}
          />
        </div>
      )}

      <ExplainDrawer
        open={explainOpen}
        loading={explainLoading}
        error={explainError}
        explanation={explanation}
        widgetTitle={explainWidgetTitle}
        onClose={() => setExplainOpen(false)}
      />
    </div>
  );
}
