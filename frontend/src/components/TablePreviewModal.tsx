import { useEffect, useState } from "react";
import { Check, Loader2, Plus, Table2, X } from "lucide-react";
import type { TablePreviewResponse } from "../types";

interface TablePreviewModalProps {
  open: boolean;
  tableName: string | null;
  loading: boolean;
  error: string | null;
  preview: TablePreviewResponse | null;
  onClose: () => void;
  onInsertPromptToken: (token: string) => void;
}

export function TablePreviewModal({
  open,
  tableName,
  loading,
  error,
  preview,
  onClose,
  onInsertPromptToken,
}: TablePreviewModalProps) {
  const [insertedCol, setInsertedCol] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  useEffect(() => {
    if (!insertedCol) return;
    const timer = window.setTimeout(() => setInsertedCol(null), 1200);
    return () => window.clearTimeout(timer);
  }, [insertedCol]);

  if (!open) return null;

  const displayName = preview?.table_name ?? tableName ?? "Table Preview";

  const handleHeaderInsert = (colName: string) => {
    const token = `${displayName}.${colName}`;
    onInsertPromptToken(token);
    setInsertedCol(colName);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[82vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
              <Table2 className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <h3 className="truncate font-mono text-sm font-semibold text-slate-900">
                {displayName}
              </h3>
              <p className="text-[11px] text-slate-500">
                {preview
                  ? `Showing ${preview.rows.length} of ${preview.total_rows.toLocaleString()} rows · Click any column header to insert into prompt`
                  : "Read-only sample preview"}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close table preview"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="min-h-[200px] flex-1 overflow-auto p-4">
          {loading ? (
            <div className="flex h-48 flex-col items-center justify-center gap-2 text-xs text-slate-500">
              <Loader2 className="h-5 w-5 animate-spin text-blue-600" />
              Loading sample rows...
            </div>
          ) : error ? (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700">
              {error}
            </div>
          ) : !preview || preview.columns.length === 0 ? (
            <p className="py-12 text-center text-xs text-slate-500">
              No columns available in this table.
            </p>
          ) : (
            <div className="overflow-auto rounded-xl border border-slate-200">
              <table className="min-w-full border-collapse text-left text-xs">
                <thead className="sticky top-0 z-10 bg-slate-100/95 backdrop-blur-xs">
                  <tr className="border-b border-slate-200">
                    {preview.columns.map((col) => {
                      const justInserted = insertedCol === col;
                      return (
                        <th key={col} className="whitespace-nowrap px-3 py-2 font-medium">
                          <button
                            type="button"
                            onClick={() => handleHeaderInsert(col)}
                            title={`Click to insert ${displayName}.${col}`}
                            className="group inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-mono text-[11px] font-semibold text-slate-700 transition hover:bg-blue-100/80 hover:text-blue-700"
                          >
                            <span>{col}</span>
                            {justInserted ? (
                              <Check className="h-3 w-3 text-emerald-600" />
                            ) : (
                              <Plus className="h-3 w-3 opacity-0 transition group-hover:opacity-100" />
                            )}
                          </button>
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {preview.rows.length === 0 ? (
                    <tr>
                      <td
                        colSpan={preview.columns.length}
                        className="px-4 py-8 text-center text-xs text-slate-400"
                      >
                        Table contains 0 rows.
                      </td>
                    </tr>
                  ) : (
                    preview.rows.map((row, rowIdx) => (
                      <tr key={rowIdx} className="hover:bg-slate-50/70">
                        {preview.columns.map((col) => {
                          const val = row[col];
                          return (
                            <td
                              key={col}
                              className="max-w-[240px] truncate whitespace-nowrap px-3.5 py-2 font-mono text-[11px] text-slate-700"
                              title={val == null ? "NULL" : String(val)}
                            >
                              {val == null ? (
                                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium italic text-slate-400">
                                  NULL
                                </span>
                              ) : (
                                String(val)
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
