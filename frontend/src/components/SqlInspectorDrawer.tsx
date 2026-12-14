import { useState } from "react";
import { Check, ChevronDown, Code2, Copy, History, Table } from "lucide-react";
import type { QueryResultPayload } from "../types";

interface SqlInspectorDrawerProps {
  result: QueryResultPayload | null;
  open: boolean;
  onClose: () => void;
}

export function SqlInspectorDrawer({ result, open, onClose }: SqlInspectorDrawerProps) {
  const [activeTab, setActiveTab] = useState<"sql" | "retries" | "data">("sql");
  const [copied, setCopied] = useState(false);

  if (!open || !result) return null;

  const handleCopy = async () => {
    if (!result.sql_query) return;
    await navigator.clipboard.writeText(result.sql_query);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="flex max-h-72 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      {/* Drawer Header & Tabs */}
      <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-4 py-2">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setActiveTab("sql")}
            className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
              activeTab === "sql"
                ? "bg-white text-blue-700 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Code2 className="h-3.5 w-3.5" />
            Executed SQL
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("retries")}
            className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
              activeTab === "retries"
                ? "bg-white text-blue-700 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <History className="h-3.5 w-3.5" />
            Retry Trace ({result.retry_history.length})
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("data")}
            className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
              activeTab === "data"
                ? "bg-white text-blue-700 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Table className="h-3.5 w-3.5" />
            Data Preview ({Math.min(result.result_rows.length, 100)}/{result.row_count})
          </button>
        </div>

        <button
          type="button"
          onClick={onClose}
          className="flex items-center gap-1 rounded-md px-2 py-1 text-xs text-slate-500 hover:bg-slate-200/70 hover:text-slate-800"
        >
          <ChevronDown className="h-3.5 w-3.5" />
          Hide
        </button>
      </div>

      {/* Tab Body */}
      <div className="flex-1 overflow-auto p-4">
        {activeTab === "sql" && (
          <div className="space-y-2.5">
            <div className="flex items-start justify-between gap-3">
              {result.sql_reasoning && (
                <p className="text-xs text-slate-600">{result.sql_reasoning}</p>
              )}
              {result.sql_query && (
                <button
                  type="button"
                  onClick={() => void handleCopy()}
                  className="flex shrink-0 items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                >
                  {copied ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-600" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      Copy SQL
                    </>
                  )}
                </button>
              )}
            </div>
            <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3 font-mono text-xs leading-relaxed text-slate-100">
              {result.sql_query || "No SQL executed."}
            </pre>
          </div>
        )}

        {activeTab === "retries" && (
          <div>
            {result.retry_history.length === 0 ? (
              <p className="text-xs text-slate-500">
                Query succeeded on the first pass with zero retries.
              </p>
            ) : (
              <div className="space-y-2.5">
                {result.retry_history.map((item) => (
                  <div
                    key={item.attempt}
                    className="rounded-xl border border-amber-200 bg-amber-50/60 p-3 text-xs"
                  >
                    <div className="mb-1 font-semibold text-amber-900">
                      Attempt #{item.attempt} — {item.stage} error
                    </div>
                    <p className="mb-2 font-mono text-[11px] text-rose-700">{item.error}</p>
                    <pre className="overflow-x-auto rounded-lg bg-slate-900 p-2 font-mono text-[11px] text-slate-100">
                      {item.sql}
                    </pre>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === "data" && (
          <div className="overflow-x-auto">
            {result.result_columns.length === 0 ? (
              <p className="text-xs text-slate-500">No tabular data available.</p>
            ) : (
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50">
                  <tr>
                    {result.result_columns.map((col) => (
                      <th
                        key={col}
                        className="whitespace-nowrap px-3 py-2 font-mono text-[11px] font-semibold text-slate-700"
                      >
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {result.result_rows.slice(0, 100).map((row, idx) => (
                    <tr key={idx} className="hover:bg-slate-50">
                      {result.result_columns.map((col) => (
                        <td
                          key={col}
                          className="whitespace-nowrap px-3 py-1.5 font-mono text-[11px] text-slate-700"
                        >
                          {row[col] == null ? (
                            <span className="text-slate-300">null</span>
                          ) : (
                            String(row[col])
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
