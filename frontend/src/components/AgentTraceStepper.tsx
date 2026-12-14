import { AlertCircle, CheckCircle2, Loader2, RefreshCw } from "lucide-react";
import type { RetryAttempt, TraceStep } from "../types";

interface AgentTraceStepperProps {
  steps: TraceStep[];
  retries: RetryAttempt[];
  liveSql?: string | null;
}

export function AgentTraceStepper({ steps, retries, liveSql }: AgentTraceStepperProps) {
  if (steps.length === 0) return null;

  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/90 p-3">
      <div className="flex flex-wrap items-center gap-2">
        {steps.map((step, idx) => (
          <div key={`${step.node}-${idx}`} className="flex items-center gap-1.5">
            <div
              className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                step.status === "running"
                  ? "border-blue-200 bg-blue-50 text-blue-700"
                  : step.status === "done"
                    ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                    : step.status === "retry"
                      ? "border-amber-200 bg-amber-50 text-amber-800"
                      : "border-rose-200 bg-rose-50 text-rose-700"
              }`}
            >
              {step.status === "running" && <Loader2 className="h-3 w-3 animate-spin" />}
              {step.status === "done" && <CheckCircle2 className="h-3 w-3" />}
              {step.status === "retry" && <RefreshCw className="h-3 w-3" />}
              {step.status === "error" && <AlertCircle className="h-3 w-3" />}
              <span>{step.label}</span>
            </div>
            {idx < steps.length - 1 && <span className="text-xs text-slate-300">→</span>}
          </div>
        ))}
      </div>

      {retries.length > 0 && (
        <div className="mt-2 space-y-1">
          {retries.map((r) => (
            <div
              key={r.attempt}
              className="rounded-lg border border-amber-200 bg-amber-50/80 px-2.5 py-1.5 text-[11px] text-amber-900"
            >
              <span className="font-semibold">
                Self-correction #{r.attempt} ({r.stage}):
              </span>{" "}
              <span className="font-mono">{r.error}</span>
            </div>
          ))}
        </div>
      )}

      {liveSql && (
        <pre className="mt-2 overflow-x-auto rounded-lg bg-slate-900 px-3 py-2 font-mono text-[11px] text-slate-100">
          {liveSql}
        </pre>
      )}
    </div>
  );
}
