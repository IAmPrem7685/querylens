import { Loader2, Sparkles, TrendingDown, TrendingUp, X } from "lucide-react";
import type { SpikeExplanation } from "../types";

interface ExplainDrawerProps {
  open: boolean;
  loading: boolean;
  error: string | null;
  explanation: SpikeExplanation | null;
  widgetTitle?: string;
  onClose: () => void;
}

export function ExplainDrawer({
  open,
  loading,
  error,
  explanation,
  widgetTitle,
  onClose,
}: ExplainDrawerProps) {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/30">
      <div className="flex h-full w-full max-w-lg flex-col border-l border-slate-200 bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
              <Sparkles className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Explain This Spike
              </h3>
              {widgetTitle && (
                <p className="text-[11px] text-slate-500">{widgetTitle}</p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {loading && (
            <div className="flex items-center gap-2.5 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600">
              <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
              Computing deterministic DuckDB variance drivers...
            </div>
          )}

          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-700">
              {error}
            </div>
          )}

          {explanation && (
            <>
              {/* Metric Delta Summary */}
              <div className="grid grid-cols-3 gap-3">
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <p className="text-[10px] font-semibold uppercase text-slate-500">
                    Selected ({explanation.selected_x})
                  </p>
                  <p className="mt-1 text-base font-bold text-slate-900">
                    {explanation.selected_metric_value.toLocaleString(undefined, {
                      maximumFractionDigits: 2,
                    })}
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <p className="text-[10px] font-semibold uppercase text-slate-500">
                    Baseline Avg
                  </p>
                  <p className="mt-1 text-base font-bold text-slate-900">
                    {explanation.baseline_metric_value.toLocaleString(undefined, {
                      maximumFractionDigits: 2,
                    })}
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <p className="text-[10px] font-semibold uppercase text-slate-500">
                    Variance
                  </p>
                  <div className="mt-1 flex items-center gap-1">
                    {explanation.delta >= 0 ? (
                      <TrendingUp className="h-4 w-4 text-emerald-600" />
                    ) : (
                      <TrendingDown className="h-4 w-4 text-rose-600" />
                    )}
                    <span
                      className={`text-sm font-bold ${
                        explanation.delta >= 0 ? "text-emerald-700" : "text-rose-700"
                      }`}
                    >
                      {explanation.delta >= 0 ? "+" : ""}
                      {explanation.delta.toLocaleString(undefined, {
                        maximumFractionDigits: 2,
                      })}
                      {explanation.pct_change != null
                        ? ` (${explanation.pct_change >= 0 ? "+" : ""}${explanation.pct_change.toFixed(1)}%)`
                        : ""}
                    </span>
                  </div>
                </div>
              </div>

              {/* Grounded Narrative */}
              <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-4">
                <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-indigo-700">
                  Grounded Analysis
                </p>
                <p className="text-xs leading-relaxed text-slate-800">
                  {explanation.narrative}
                </p>
              </div>

              {/* Verified Mathematical Drivers Table */}
              <div>
                <h4 className="mb-2 text-xs font-semibold text-slate-700">
                  Top Verified DuckDB Drivers ({explanation.metric_column})
                </h4>
                {explanation.drivers.length === 0 ? (
                  <p className="rounded-xl border border-dashed border-slate-200 p-4 text-xs text-slate-500">
                    No secondary categorical dimensions were available for variance decomposition.
                  </p>
                ) : (
                  <div className="overflow-hidden rounded-xl border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                      <thead className="bg-slate-50">
                        <tr>
                          <th className="px-3 py-2 font-semibold text-slate-600">Dimension</th>
                          <th className="px-3 py-2 font-semibold text-slate-600">Slice</th>
                          <th className="px-3 py-2 text-right font-semibold text-slate-600">
                            Baseline
                          </th>
                          <th className="px-3 py-2 text-right font-semibold text-slate-600">
                            Selected
                          </th>
                          <th className="px-3 py-2 text-right font-semibold text-slate-600">
                            Delta
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 bg-white">
                        {explanation.drivers.map((drv, i) => (
                          <tr key={`${drv.dimension}-${drv.value}-${i}`}>
                            <td className="px-3 py-2 font-mono text-[11px] text-slate-600">
                              {drv.dimension}
                            </td>
                            <td className="px-3 py-2 font-medium text-slate-900">
                              {drv.value}
                            </td>
                            <td className="px-3 py-2 text-right font-mono text-[11px] text-slate-500">
                              {drv.baseline_value.toLocaleString()}
                            </td>
                            <td className="px-3 py-2 text-right font-mono text-[11px] text-slate-900">
                              {drv.selected_value.toLocaleString()}
                            </td>
                            <td
                              className={`px-3 py-2 text-right font-mono text-[11px] font-semibold ${
                                drv.delta >= 0 ? "text-emerald-700" : "text-rose-700"
                              }`}
                            >
                              {drv.delta >= 0 ? "+" : ""}
                              {drv.delta.toLocaleString()} ({drv.pct_impact >= 0 ? "+" : ""}
                              {drv.pct_impact.toFixed(1)}%)
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
