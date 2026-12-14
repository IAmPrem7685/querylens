import { useRef, useState } from "react";
import Plotly from "plotly.js-dist-min";
import createPlotlyComponent from "react-plotly.js/factory";
import {
  BarChart3,
  Check,
  Code2,
  Download,
  ImageDown,
  Loader2,
  Pin,
  Sparkles,
} from "lucide-react";
import { getExportCsvUrl } from "../api/client";
import type { ChartSpec, ChartType, QueryResultPayload } from "../types";

const Plot = createPlotlyComponent(Plotly);

const CHART_TYPE_OPTIONS: { value: ChartType; label: string }[] = [
  { value: "bar", label: "Bar" },
  { value: "line", label: "Line" },
  { value: "scatter", label: "Scatter" },
  { value: "pie", label: "Pie" },
  { value: "histogram", label: "Histogram" },
  { value: "heatmap", label: "Heatmap" },
  { value: "kpi", label: "KPI" },
  { value: "table", label: "Table" },
];

interface ChartCanvasProps {
  sessionId: string | null;
  result: QueryResultPayload | null;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
  onSwitchChartType: (nextSpec: ChartSpec) => Promise<void>;
  onPinToDashboard?: (result: QueryResultPayload) => Promise<void>;
  onPointClick?: (clickedValue: string) => void;
}

export function ChartCanvas({
  sessionId,
  result,
  inspectorOpen,
  onToggleInspector,
  onSwitchChartType,
  onPinToDashboard,
  onPointClick,
}: ChartCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [recharting, setRecharting] = useState(false);
  const [pinning, setPinning] = useState(false);
  const [pinnedJustNow, setPinnedJustNow] = useState(false);

  const handlePin = async () => {
    if (!result || !onPinToDashboard || pinning) return;
    setPinning(true);
    try {
      await onPinToDashboard(result);
      setPinnedJustNow(true);
      setTimeout(() => setPinnedJustNow(false), 1800);
    } finally {
      setPinning(false);
    }
  };

  const handleChartTypeChange = async (newType: ChartType) => {
    if (!result?.chart_spec || recharting) return;
    setRecharting(true);
    try {
      await onSwitchChartType({
        ...result.chart_spec,
        chart_type: newType,
      });
    } finally {
      setRecharting(false);
    }
  };

  const handleDownloadPng = async () => {
    const plotEl = containerRef.current?.querySelector(".js-plotly-plot") as HTMLElement | null;
    if (!plotEl) return;
    await Plotly.downloadImage(plotEl, {
      format: "png",
      width: 1200,
      height: 700,
      filename: (result?.chart_spec?.title || "querylens_chart")
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_"),
    });
  };

  if (!result || result.intent !== "analytics" || !result.plotly_figure) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white/70 p-8 text-center">
        <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-50 text-blue-600">
          <BarChart3 className="h-6 w-6" />
        </div>
        <h2 className="text-sm font-semibold text-slate-800">
          Interactive Visualization Canvas
        </h2>
        <p className="mt-1 max-w-md text-xs text-slate-500">
          Load a sample dataset or upload your own Excel, CSV, or SQLite file, then ask a question
          to generate verified DuckDB SQL and an interactive Plotly chart.
        </p>
      </div>
    );
  }

  const activeType = result.chart_spec?.chart_type ?? "table";

  return (
    <div className="flex flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xs">
      {/* Chart Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
            {result.row_count.toLocaleString()} {result.row_count === 1 ? "row" : "rows"}
          </span>
          {result.execution_time_ms != null && (
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
              {result.execution_time_ms.toFixed(1)} ms
            </span>
          )}
          {result.retry_count > 0 && (
            <span className="rounded-md bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
              Self-corrected ({result.retry_count}{" "}
              {result.retry_count === 1 ? "retry" : "retries"})
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Manual Chart Type Switcher */}
          <div className="flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 p-0.5">
            {CHART_TYPE_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                disabled={recharting}
                onClick={() => void handleChartTypeChange(opt.value)}
                className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
                  activeType === opt.value
                    ? "bg-white text-blue-700 shadow-2xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {opt.label}
              </button>
            ))}
            {recharting && <Loader2 className="mx-1 h-3.5 w-3.5 animate-spin text-blue-600" />}
          </div>

          <button
            type="button"
            onClick={() => void handleDownloadPng()}
            className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <ImageDown className="h-3.5 w-3.5 text-slate-500" />
            PNG
          </button>

          {sessionId && (
            <a
              href={getExportCsvUrl(sessionId)}
              download
              className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Download className="h-3.5 w-3.5 text-slate-500" />
              CSV
            </a>
          )}

          <button
            type="button"
            onClick={onToggleInspector}
            className={`flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              inspectorOpen
                ? "border-blue-300 bg-blue-50 text-blue-700"
                : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            <Code2 className="h-3.5 w-3.5" />
            Inspect SQL
          </button>

          {onPinToDashboard && result.sql_query && result.chart_spec && (
            <button
              type="button"
              disabled={pinning}
              onClick={() => void handlePin()}
              className={`flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                pinnedJustNow
                  ? "border-emerald-300 bg-emerald-50 text-emerald-700"
                  : "border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100"
              }`}
            >
              {pinning ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : pinnedJustNow ? (
                <Check className="h-3.5 w-3.5" />
              ) : (
                <Pin className="h-3.5 w-3.5" />
              )}
              {pinnedJustNow ? "Pinned" : "Pin to Dashboard"}
            </button>
          )}
        </div>
      </div>

      {/* Insight Summary */}
      {result.insight_summary && (
        <div className="flex items-start gap-2 border-b border-slate-100 bg-blue-50/50 px-4 py-2.5">
          <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" />
          <p className="text-xs leading-relaxed text-slate-700">{result.insight_summary}</p>
        </div>
      )}

      {/* Plotly Interactive Canvas */}
      <div ref={containerRef} className="min-h-[360px] flex-1 p-2">
        <Plot
          data={result.plotly_figure.data as never}
          layout={{
            ...(result.plotly_figure.layout as Record<string, unknown>),
            autosize: true,
          }}
          config={{
            responsive: true,
            displaylogo: false,
            modeBarButtonsToRemove: ["lasso2d", "select2d"],
          }}
          useResizeHandler
          style={{ width: "100%", height: "100%" }}
          onClick={
            onPointClick
              ? (eventData) => {
                  const pt = eventData?.points?.[0] as
                    | { x?: unknown; label?: unknown }
                    | undefined;
                  const val = pt?.label ?? pt?.x;
                  if (val != null) onPointClick(String(val));
                }
              : undefined
          }
        />
      </div>
    </div>
  );
}
