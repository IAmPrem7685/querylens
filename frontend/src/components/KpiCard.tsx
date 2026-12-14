import { AlertCircle, ArrowLeft, ArrowRight, Code2, Compass, Loader2, Trash2 } from "lucide-react";
import type { DashboardWidget } from "../types";

interface KpiCardProps {
  widget: DashboardWidget;
  canMoveLeft: boolean;
  canMoveRight: boolean;
  onMove: (dir: -1 | 1) => void;
  onRemove: () => void;
  onDeepDive: () => void;
  onInspectSql: () => void;
}

function formatKpiValue(val: string | number | null | undefined): string {
  if (val == null) return "—";
  if (typeof val === "number") {
    if (Math.abs(val) >= 1000) {
      return val.toLocaleString(undefined, { maximumFractionDigits: 2 });
    }
    return Number.isInteger(val) ? val.toLocaleString() : val.toFixed(2);
  }
  return String(val);
}

export function KpiCard({
  widget,
  canMoveLeft,
  canMoveRight,
  onMove,
  onRemove,
  onDeepDive,
  onInspectSql,
}: KpiCardProps) {
  return (
    <div className="flex h-full flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs transition hover:border-slate-300">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-xs font-semibold uppercase tracking-wide text-slate-500">
            {widget.title}
          </p>
          {widget.bound_tables.length > 0 && (
            <p className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
              {widget.bound_tables.join(", ")}
            </p>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-0.5">
          <button
            type="button"
            title="Inspect SQL"
            onClick={onInspectSql}
            className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <Code2 className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title="Deep-Dive in Explorer"
            onClick={onDeepDive}
            className="rounded p-1 text-slate-400 hover:bg-blue-50 hover:text-blue-600"
          >
            <Compass className="h-3.5 w-3.5" />
          </button>
          {canMoveLeft && (
            <button
              type="button"
              title="Move Left"
              onClick={() => onMove(-1)}
              className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
            </button>
          )}
          {canMoveRight && (
            <button
              type="button"
              title="Move Right"
              onClick={() => onMove(1)}
              className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            >
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            type="button"
            title="Remove Card"
            onClick={onRemove}
            className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="mt-3">
        {widget.loading ? (
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
            Computing metric...
          </div>
        ) : widget.error ? (
          <div className="flex items-start gap-1.5 rounded-lg bg-rose-50 p-2 text-[11px] text-rose-700">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span className="line-clamp-2">{widget.error}</span>
          </div>
        ) : (
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-2xl font-bold tracking-tight text-slate-900">
              {formatKpiValue(widget.kpi_value)}
            </span>
            {widget.kpi_delta && (
              <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                {widget.kpi_delta}
              </span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
