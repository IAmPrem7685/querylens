import { memo, useMemo, useState } from "react";
import Plotly from "plotly.js-dist-min";
import createPlotlyComponent from "react-plotly.js/factory";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Code2,
  Compass,
  Loader2,
  Sparkles,
  Trash2,
} from "lucide-react";
import type { ChartType, DashboardWidget } from "../types";
import { KpiCard } from "./KpiCard";

const Plot = createPlotlyComponent(Plotly);

const PLOT_CONFIG = {
  responsive: true,
  displaylogo: false,
  modeBarButtonsToRemove: ["lasso2d", "select2d"] as never,
};

interface MemoPlotProps {
  figure: NonNullable<DashboardWidget["plotly_figure"]>;
  onPointSelected: (val: string) => void;
}

const MemoPlot = memo(function MemoPlot({
  figure,
  onPointSelected,
}: MemoPlotProps) {
  const layout = useMemo(
    () => ({
      ...(figure.layout as Record<string, unknown>),
      autosize: true,
      margin: { l: 48, r: 18, t: 36, b: 44 },
    }),
    [figure.layout]
  );

  return (
    <Plot
      data={figure.data as never}
      layout={layout}
      config={PLOT_CONFIG}
      useResizeHandler
      style={{ width: "100%", height: "100%" }}
      onClick={(eventData) => {
        const pt = eventData?.points?.[0] as { x?: unknown; label?: unknown } | undefined;
        const rawVal = pt?.label ?? pt?.x;
        if (rawVal == null) return;
        onPointSelected(String(rawVal));
      }}
    />
  );
});

const QUICK_CHART_TYPES: { value: ChartType; label: string }[] = [
  { value: "bar", label: "Bar" },
  { value: "line", label: "Line" },
  { value: "pie", label: "Pie" },
  { value: "scatter", label: "Scatter" },
  { value: "table", label: "Table" },
];

function colSpanClass(span: 3 | 4 | 6 | 12): string {
  switch (span) {
    case 3:
      return "col-span-12 md:col-span-6 xl:col-span-3";
    case 4:
      return "col-span-12 md:col-span-4";
    case 6:
      return "col-span-12 lg:col-span-6";
    case 12:
    default:
      return "col-span-12";
  }
}

interface DashboardGridProps {
  widgets: DashboardWidget[];
  onMoveWidget: (widgetId: string, dir: -1 | 1) => void;
  onRemoveWidget: (widgetId: string) => void;
  onRechartWidget: (widgetId: string, chartType: ChartType) => Promise<void>;
  onDeepDiveWidget: (widgetId: string) => Promise<void>;
  onCrossFilterPoint: (widget: DashboardWidget, clickedValue: string) => void;
  onExplainPoint: (widget: DashboardWidget, clickedValue: string) => void;
}

export function DashboardGrid({
  widgets,
  onMoveWidget,
  onRemoveWidget,
  onRechartWidget,
  onDeepDiveWidget,
  onCrossFilterPoint,
  onExplainPoint,
}: DashboardGridProps) {
  const [openSqlMap, setOpenSqlMap] = useState<Record<string, boolean>>({});
  const [selectedPoints, setSelectedPoints] = useState<Record<string, string>>({});

  if (widgets.length === 0) return null;

  return (
    <div className="grid grid-cols-12 gap-4">
      {widgets.map((widget, idx) => {
        const spanCls = colSpanClass(widget.col_span);

        if (widget.kind === "kpi") {
          return (
            <div key={widget.id} className={spanCls}>
              <KpiCard
                widget={widget}
                canMoveLeft={idx > 0}
                canMoveRight={idx < widgets.length - 1}
                onMove={(dir) => onMoveWidget(widget.id, dir)}
                onRemove={() => onRemoveWidget(widget.id)}
                onDeepDive={() => void onDeepDiveWidget(widget.id)}
                onInspectSql={() =>
                  setOpenSqlMap((prev) => ({ ...prev, [widget.id]: !prev[widget.id] }))
                }
              />
              {openSqlMap[widget.id] && (
                <pre className="mt-1.5 max-h-36 overflow-auto rounded-xl bg-slate-900 p-2.5 font-mono text-[10px] text-slate-100">
                  {widget.effective_sql || widget.base_sql || "No SQL"}
                </pre>
              )}
            </div>
          );
        }

        const activeChartType = widget.chart_spec?.chart_type ?? "bar";
        const clickedX = selectedPoints[widget.id];
        const sqlOpen = openSqlMap[widget.id] ?? false;

        return (
          <div
            key={widget.id}
            className={`${spanCls} flex flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xs`}
          >
            {/* Card Header */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <h3 className="truncate text-xs font-semibold text-slate-800">
                    {widget.title}
                  </h3>
                  {!widget.loading && !widget.error && (
                    <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                      {widget.row_count} rows
                    </span>
                  )}
                </div>
                {widget.insight_summary && (
                  <p className="mt-0.5 line-clamp-1 text-[11px] text-slate-500">
                    {widget.insight_summary}
                  </p>
                )}
              </div>

              <div className="flex shrink-0 flex-wrap items-center gap-1">
                {clickedX && (
                  <button
                    type="button"
                    onClick={() => onExplainPoint(widget, clickedX)}
                    className="flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                  >
                    <Sparkles className="h-3 w-3" />
                    Explain &ldquo;{clickedX}&rdquo;
                  </button>
                )}

                {!widget.loading && !widget.error && (
                  <select
                    aria-label="Switch chart type"
                    value={activeChartType}
                    onChange={(e) =>
                      void onRechartWidget(widget.id, e.target.value as ChartType)
                    }
                    className="rounded-md border border-slate-200 bg-slate-50 px-1.5 py-1 text-[11px] font-medium text-slate-700"
                  >
                    {QUICK_CHART_TYPES.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                )}

                <button
                  type="button"
                  title="Deep-Dive in Explorer"
                  onClick={() => void onDeepDiveWidget(widget.id)}
                  className="flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700"
                >
                  <Compass className="h-3 w-3" />
                  Deep-Dive
                </button>

                <button
                  type="button"
                  title="Inspect SQL"
                  onClick={() =>
                    setOpenSqlMap((prev) => ({ ...prev, [widget.id]: !prev[widget.id] }))
                  }
                  className={`rounded p-1 ${
                    sqlOpen
                      ? "bg-blue-50 text-blue-700"
                      : "text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                  }`}
                >
                  <Code2 className="h-3.5 w-3.5" />
                </button>

                {idx > 0 && (
                  <button
                    type="button"
                    title="Move Left"
                    onClick={() => onMoveWidget(widget.id, -1)}
                    className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                  >
                    <ArrowLeft className="h-3.5 w-3.5" />
                  </button>
                )}
                {idx < widgets.length - 1 && (
                  <button
                    type="button"
                    title="Move Right"
                    onClick={() => onMoveWidget(widget.id, 1)}
                    className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                  >
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                )}
                <button
                  type="button"
                  title="Remove Card"
                  onClick={() => onRemoveWidget(widget.id)}
                  className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            {/* Chart Body */}
            <div className="relative h-72 w-full p-2">
              {widget.loading ? (
                <div className="flex h-full flex-col items-center justify-center gap-2 text-xs text-slate-400">
                  <Loader2 className="h-5 w-5 animate-spin text-blue-600" />
                  Building {widget.title}...
                </div>
              ) : widget.error ? (
                <div className="flex h-full items-center justify-center p-4">
                  <div className="flex max-w-md items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>{widget.error}</span>
                  </div>
                </div>
              ) : widget.plotly_figure ? (
                <MemoPlot
                  figure={widget.plotly_figure}
                  onPointSelected={(valStr) => {
                    setSelectedPoints((prev) => ({ ...prev, [widget.id]: valStr }));
                    if (activeChartType === "bar" || activeChartType === "pie") {
                      onCrossFilterPoint(widget, valStr);
                    } else {
                      onExplainPoint(widget, valStr);
                    }
                  }}
                />
              ) : null}
            </div>

            {sqlOpen && (
              <div className="border-t border-slate-100 bg-slate-900 p-3">
                <pre className="max-h-36 overflow-auto font-mono text-[11px] text-slate-100">
                  {widget.effective_sql || widget.base_sql || "No SQL"}
                </pre>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
