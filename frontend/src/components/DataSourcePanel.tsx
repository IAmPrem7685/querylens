import { useEffect, useRef, useState } from "react";
import {
  Database,
  FileSpreadsheet,
  Link2,
  Loader2,
  Upload,
  X,
} from "lucide-react";
import {
  deleteSemanticNote,
  fetchGlossary,
  fetchTablePreview,
  upsertSemanticNote,
} from "../api/client";
import type { DatabaseProfile, SemanticNote, TablePreviewResponse } from "../types";
import { SchemaExplorer } from "./SchemaExplorer";
import { TablePreviewModal } from "./TablePreviewModal";

interface DataSourcePanelProps {
  sessionId: string | null;
  profile: DatabaseProfile | null;
  loading: boolean;
  error: string | null;
  onUploadFile: (file: File) => Promise<void>;
  onLoadSample: (sample: "sales" | "ecommerce" | "enterprise_saas") => Promise<void>;
  onConnectUri: (uri: string, schema: string) => Promise<void>;
  onInsertPromptToken: (token: string) => void;
}

export function DataSourcePanel({
  sessionId,
  profile,
  loading,
  error,
  onUploadFile,
  onLoadSample,
  onConnectUri,
  onInsertPromptToken,
}: DataSourcePanelProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [uriInput, setUriInput] = useState("");
  const [schemaInput, setSchemaInput] = useState("public");
  const [modalError, setModalError] = useState<string | null>(null);

  // Table preview modal state
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewTableName, setPreviewTableName] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewData, setPreviewData] = useState<TablePreviewResponse | null>(null);

  // Session glossary state
  const [glossaryNotes, setGlossaryNotes] = useState<SemanticNote[]>([]);
  const [glossarySaving, setGlossarySaving] = useState(false);
  const [glossaryError, setGlossaryError] = useState<string | null>(null);

  useEffect(() => {
    setPreviewOpen(false);
    setPreviewData(null);
    setGlossaryError(null);
    if (!sessionId) {
      setGlossaryNotes([]);
      return;
    }
    let cancelled = false;
    void fetchGlossary(sessionId)
      .then((notes) => {
        if (!cancelled) setGlossaryNotes(notes);
      })
      .catch(() => {
        if (!cancelled) setGlossaryNotes([]);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  const handlePreviewTable = async (tableName: string) => {
    if (!sessionId) return;
    setPreviewTableName(tableName);
    setPreviewOpen(true);
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const res = await fetchTablePreview(sessionId, tableName, 10);
      setPreviewData(res);
    } catch (err) {
      setPreviewData(null);
      setPreviewError(err instanceof Error ? err.message : "Failed to load preview.");
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleUpsertNote = async (note: SemanticNote) => {
    if (!sessionId) return;
    setGlossarySaving(true);
    setGlossaryError(null);
    try {
      const updated = await upsertSemanticNote(sessionId, note);
      setGlossaryNotes(updated);
    } catch (err) {
      setGlossaryError(err instanceof Error ? err.message : "Failed to save note.");
    } finally {
      setGlossarySaving(false);
    }
  };

  const handleDeleteNote = async (targetKey: string) => {
    if (!sessionId) return;
    setGlossarySaving(true);
    setGlossaryError(null);
    try {
      const updated = await deleteSemanticNote(sessionId, targetKey);
      setGlossaryNotes(updated);
    } catch (err) {
      setGlossaryError(err instanceof Error ? err.message : "Failed to delete note.");
    } finally {
      setGlossarySaving(false);
    }
  };

  const handleFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    await onUploadFile(files[0]);
  };

  const handleConnectSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uriInput.trim()) {
      setModalError("Please enter a SQLite or PostgreSQL URI.");
      return;
    }
    setModalError(null);
    try {
      await onConnectUri(uriInput.trim(), schemaInput.trim() || "public");
      setModalOpen(false);
      setUriInput("");
    } catch (err) {
      setModalError(err instanceof Error ? err.message : "Failed to connect.");
    }
  };

  return (
    <aside className="flex h-full w-80 shrink-0 flex-col border-r border-slate-200 bg-white">
      {/* Brand header */}
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-600 text-white shadow-sm">
            <Database className="h-4 w-4" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight text-slate-900">QueryLens</h1>
            <p className="text-[11px] text-slate-500">Agentic Analytics Engine</p>
          </div>
        </div>
        {loading && <Loader2 className="h-4 w-4 animate-spin text-blue-600" />}
      </div>

      {/* Upload + Sample + DB Connect controls */}
      <div className="space-y-3 border-b border-slate-200 p-4">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            void handleFiles(e.dataTransfer.files);
          }}
          onClick={() => fileInputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") fileInputRef.current?.click();
          }}
          className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-3 py-4 text-center transition ${
            dragging
              ? "border-blue-500 bg-blue-50"
              : "border-slate-300 bg-slate-50/70 hover:border-blue-400 hover:bg-blue-50/40"
          }`}
        >
          <Upload className="mb-1.5 h-5 w-5 text-blue-600" />
          <span className="text-xs font-medium text-slate-700">
            Drop Excel, CSV, or SQLite file
          </span>
          <span className="mt-0.5 text-[11px] text-slate-400">.xlsx, .csv, .sqlite, .db</span>
          <input
            ref={fileInputRef}
            type="file"
            accept=".xlsx,.xlsm,.csv,.sqlite,.sqlite3,.db"
            className="hidden"
            onChange={(e) => {
              void handleFiles(e.target.files);
              e.target.value = "";
            }}
          />
        </div>

        <div className="space-y-1.5">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Sample Datasets
          </p>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={loading}
              onClick={() => void onLoadSample("sales")}
              className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-left text-xs font-medium text-slate-700 shadow-2xs transition hover:border-blue-300 hover:bg-blue-50/50 disabled:opacity-50"
            >
              <FileSpreadsheet className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
              <span className="truncate">Messy Sales</span>
            </button>
            <button
              type="button"
              disabled={loading}
              onClick={() => void onLoadSample("ecommerce")}
              className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-left text-xs font-medium text-slate-700 shadow-2xs transition hover:border-blue-300 hover:bg-blue-50/50 disabled:opacity-50"
            >
              <Database className="h-3.5 w-3.5 shrink-0 text-indigo-600" />
              <span className="truncate">Ecommerce DB</span>
            </button>
            <button
              type="button"
              disabled={loading}
              onClick={() => void onLoadSample("enterprise_saas")}
              className="col-span-2 flex items-center justify-between gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-left text-xs font-medium text-slate-700 shadow-2xs transition hover:border-blue-300 hover:bg-blue-50/50 disabled:opacity-50"
            >
              <span className="flex items-center gap-1.5 truncate">
                <Database className="h-3.5 w-3.5 shrink-0 text-blue-600" />
                Enterprise SaaS DB
              </span>
              <span className="shrink-0 rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-medium text-blue-700">
                6 tables
              </span>
            </button>
          </div>
        </div>

        <button
          type="button"
          disabled={loading}
          onClick={() => setModalOpen(true)}
          className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50"
        >
          <Link2 className="h-3.5 w-3.5 text-slate-500" />
          Connect SQLite / Postgres URI
        </button>

        {error && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}
      </div>

      {/* Schema Explorer */}
      <div className="flex-1 overflow-y-auto p-4">
        <div className="mb-2.5 flex items-center justify-between">
          <h2 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Schema Explorer
          </h2>
          {profile && (
            <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-medium text-blue-700">
              {profile.tables.length} {profile.tables.length === 1 ? "table" : "tables"}
            </span>
          )}
        </div>

        {!profile ? (
          <p className="rounded-lg border border-dashed border-slate-200 p-3 text-xs text-slate-500">
            Load a sample dataset or upload a file to inspect profiled columns, types, and value ranges.
          </p>
        ) : (
          <SchemaExplorer
            profile={profile}
            glossaryNotes={glossaryNotes}
            glossarySaving={glossarySaving}
            glossaryError={glossaryError}
            onPreviewTable={(tbl) => void handlePreviewTable(tbl)}
            onInsertPromptToken={onInsertPromptToken}
            onUpsertNote={handleUpsertNote}
            onDeleteNote={handleDeleteNote}
          />
        )}
      </div>

      <TablePreviewModal
        open={previewOpen}
        tableName={previewTableName}
        loading={previewLoading}
        error={previewError}
        preview={previewData}
        onClose={() => setPreviewOpen(false)}
        onInsertPromptToken={onInsertPromptToken}
      />

      {/* Database URI Modal */}
      {modalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-5 shadow-xl">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-900">Connect Read-Only Database</h3>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleConnectSubmit} className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  Connection URI
                </label>
                <input
                  type="text"
                  value={uriInput}
                  onChange={(e) => setUriInput(e.target.value)}
                  placeholder="sqlite:///path/to/db.sqlite or postgresql://user:pass@host:5432/db"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  Postgres Schema (optional)
                </label>
                <input
                  type="text"
                  value={schemaInput}
                  onChange={(e) => setSchemaInput(e.target.value)}
                  placeholder="public"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
                />
              </div>
              {modalError && (
                <p className="rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {modalError}
                </p>
              )}
              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={loading}
                  className="rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  Connect Read-Only
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </aside>
  );
}
