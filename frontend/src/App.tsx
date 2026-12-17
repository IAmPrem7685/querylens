import { useRef, useState } from "react";
import { Compass, KeyRound, LayoutDashboard, X } from "lucide-react";
import {
  connectDatabase,
  getStoredApiKey,
  loadSampleDataset,
  pinExplorerChart,
  rechartSessionResult,
  setStoredApiKey,
  streamAnalyticsQuery,
  uploadDataset,
} from "./api/client";
import { ChartCanvas } from "./components/ChartCanvas";
import { ChatPanel } from "./components/ChatPanel";
import { DashboardView } from "./components/DashboardView";
import { DataSourcePanel } from "./components/DataSourcePanel";
import { SqlInspectorDrawer } from "./components/SqlInspectorDrawer";
import type {
  ChartSpec,
  ChatTurn,
  DashboardManifest,
  DatabaseProfile,
  QueryResultPayload,
  SessionResponse,
} from "./types";

export default function App() {
  const [workspace, setWorkspace] = useState<"explorer" | "dashboard">("explorer");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [profile, setProfile] = useState<DatabaseProfile | null>(null);
  const [suggestedPrompts, setSuggestedPrompts] = useState<string[]>([]);
  const [sourceLoading, setSourceLoading] = useState(false);
  const [sourceError, setSourceError] = useState<string | null>(null);

  // V1 Explorer state
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  // V2 Dashboard Studio state
  const [dashboardManifest, setDashboardManifest] = useState<DashboardManifest | null>(null);

  // Prompt insertion tokens from Schema Explorer / Table Preview
  const [explorerInsert, setExplorerInsert] = useState<{ id: number; token: string } | null>(null);
  const [dashboardInsert, setDashboardInsert] = useState<{ id: number; token: string } | null>(null);

  // BYOK API Key modal state (stored only in sessionStorage)
  const [keyModalOpen, setKeyModalOpen] = useState(false);
  const [apiKeyDraft, setApiKeyDraft] = useState(() => getStoredApiKey());
  const [hasCustomKey, setHasCustomKey] = useState(() => Boolean(getStoredApiKey()));

  const applySession = (resp: SessionResponse) => {
    abortRef.current?.abort();
    setSessionId(resp.session_id);
    setProfile(resp.profile);
    setSuggestedPrompts(resp.suggested_prompts);
    setTurns([]);
    setActiveTurnId(null);
    setInspectorOpen(false);
    setDashboardManifest(null);
    setSourceError(null);
  };

  const handleUploadFile = async (file: File) => {
    setSourceLoading(true);
    setSourceError(null);
    try {
      const resp = await uploadDataset(file);
      applySession(resp);
    } catch (err) {
      setSourceError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setSourceLoading(false);
    }
  };

  const handleLoadSample = async (sample: "sales" | "ecommerce" | "enterprise_saas") => {
    setSourceLoading(true);
    setSourceError(null);
    try {
      const resp = await loadSampleDataset(sample);
      applySession(resp);
    } catch (err) {
      setSourceError(err instanceof Error ? err.message : "Failed to load sample.");
    } finally {
      setSourceLoading(false);
    }
  };

  const handleConnectUri = async (uri: string, schema: string) => {
    setSourceLoading(true);
    setSourceError(null);
    try {
      const resp = await connectDatabase(uri, schema);
      applySession(resp);
    } finally {
      setSourceLoading(false);
    }
  };

  const updateTurn = (turnId: string, updater: (prev: ChatTurn) => ChatTurn) => {
    setTurns((prev) => prev.map((t) => (t.id === turnId ? updater(t) : t)));
  };

  const handleSubmitPrompt = async (prompt: string) => {
    if (!sessionId || streaming) return;

    const turnId = `turn-${Date.now()}`;
    const newTurn: ChatTurn = {
      id: turnId,
      prompt,
      status: "streaming",
      traceSteps: [],
      retries: [],
    };

    setTurns((prev) => [...prev, newTurn]);
    setActiveTurnId(turnId);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamAnalyticsQuery(
        sessionId,
        prompt,
        {
          onNodeStart: ({ node, label }) => {
            updateTurn(turnId, (turn) => {
              const updatedSteps = turn.traceSteps.map((s) =>
                s.status === "running" ? { ...s, status: "done" as const } : s
              );
              return {
                ...turn,
                traceSteps: [...updatedSteps, { node, label, status: "running" }],
              };
            });
          },
          onSqlGenerated: ({ sql_query }) => {
            updateTurn(turnId, (turn) => ({ ...turn, liveSql: sql_query }));
          },
          onRetryTriggered: ({ attempt, stage, error, failed_sql }) => {
            updateTurn(turnId, (turn) => ({
              ...turn,
              traceSteps: turn.traceSteps.map((s, i) =>
                i === turn.traceSteps.length - 1 ? { ...s, status: "retry" } : s
              ),
              retries: [...turn.retries, { attempt, stage, error, sql: failed_sql }],
            }));
          },
          onResultReady: (payload) => {
            updateTurn(turnId, (turn) => ({
              ...turn,
              status: "done",
              traceSteps: turn.traceSteps.map((s) =>
                s.status === "running" ? { ...s, status: "done" } : s
              ),
              result: payload,
            }));
          },
          onError: ({ message }) => {
            updateTurn(turnId, (turn) => ({
              ...turn,
              status: "error",
              traceSteps: turn.traceSteps.map((s) =>
                s.status === "running" ? { ...s, status: "error" } : s
              ),
              error: message,
            }));
          },
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        updateTurn(turnId, (turn) => ({
          ...turn,
          status: "error",
          error: err instanceof Error ? err.message : "Streaming query failed.",
        }));
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
    setStreaming(false);
  };

  const handleSwitchChartType = async (nextSpec: ChartSpec) => {
    if (!sessionId || !activeTurnId) return;
    const updated = await rechartSessionResult(sessionId, nextSpec);
    updateTurn(activeTurnId, (turn) => {
      if (!turn.result) return turn;
      return {
        ...turn,
        result: {
          ...turn.result,
          chart_spec: updated.chart_spec,
          plotly_figure: updated.plotly_figure,
        },
      };
    });
  };

  const handlePinToDashboard = async (result: QueryResultPayload) => {
    if (!sessionId || !result.sql_query || !result.chart_spec) return;
    const res = await pinExplorerChart({
      session_id: sessionId,
      title: result.chart_spec.title,
      sql_query: result.sql_query,
      chart_spec: result.chart_spec,
      plotly_figure: result.plotly_figure,
      insight_summary: result.insight_summary,
      result_columns: result.result_columns,
      result_rows: result.result_rows,
      row_count: result.row_count,
    });
    setDashboardManifest(res.manifest);
  };

  const handleDeepDiveToExplorer = (prompt: string, result: QueryResultPayload) => {
    const turnId = `deepdive-${Date.now()}`;
    const seededTurn: ChatTurn = {
      id: turnId,
      prompt,
      status: "done",
      traceSteps: [{ node: "deep_dive", label: "Imported from Dashboard", status: "done" }],
      retries: [],
      result,
    };
    setTurns((prev) => [...prev, seededTurn]);
    setActiveTurnId(turnId);
    setWorkspace("explorer");
  };

  const handleSaveApiKey = (e: React.FormEvent) => {
    e.preventDefault();
    setStoredApiKey(apiKeyDraft);
    setHasCustomKey(Boolean(apiKeyDraft.trim()));
    setKeyModalOpen(false);
  };

  const handleInsertPromptToken = (token: string) => {
    const req = { id: Date.now() + Math.random(), token };
    if (workspace === "explorer") {
      setExplorerInsert(req);
    } else {
      setDashboardInsert(req);
    }
  };

  const activeTurn =
    turns.find((t) => t.id === activeTurnId) ??
    [...turns].reverse().find((t) => t.result != null) ??
    null;

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-slate-100">
      <DataSourcePanel
        sessionId={sessionId}
        profile={profile}
        loading={sourceLoading}
        error={sourceError}
        onUploadFile={handleUploadFile}
        onLoadSample={handleLoadSample}
        onConnectUri={handleConnectUri}
        onInsertPromptToken={handleInsertPromptToken}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* Top Workspace Header */}
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-2.5">
          <div className="flex items-center gap-1 rounded-xl border border-slate-200 bg-slate-100 p-1">
            <button
              type="button"
              onClick={() => setWorkspace("explorer")}
              className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                workspace === "explorer"
                  ? "bg-white text-blue-700 shadow-2xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Compass className="h-3.5 w-3.5" />
              Deep-Dive Explorer
            </button>
            <button
              type="button"
              onClick={() => setWorkspace("dashboard")}
              className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                workspace === "dashboard"
                  ? "bg-white text-indigo-700 shadow-2xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <LayoutDashboard className="h-3.5 w-3.5" />
              Dashboard Studio
              {dashboardManifest && dashboardManifest.widgets.length > 0 && (
                <span className="rounded-full bg-indigo-100 px-1.5 py-0.5 text-[10px] text-indigo-700">
                  {dashboardManifest.widgets.length}
                </span>
              )}
            </button>
          </div>

          <div className="flex items-center gap-2">
            {profile && (
              <span className="hidden rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-medium text-slate-600 sm:inline-block">
                Active DB: <strong className="text-slate-800">{profile.source_label}</strong>
              </span>
            )}
            <button
              type="button"
              onClick={() => {
                setApiKeyDraft(getStoredApiKey());
                setKeyModalOpen(true);
              }}
              className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                hasCustomKey
                  ? "border-emerald-300 bg-emerald-50 text-emerald-700"
                  : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              <KeyRound className="h-3.5 w-3.5" />
              {hasCustomKey ? "BYOK Active" : "API Key"}
            </button>
          </div>
        </header>

        {/* Active Workspace */}
        {workspace === "explorer" ? (
          <main className="flex min-w-0 flex-1 flex-col gap-3 overflow-hidden p-4">
            <ChatPanel
              hasSession={Boolean(sessionId)}
              sourceLabel={profile?.source_label ?? null}
              suggestedPrompts={suggestedPrompts}
              turns={turns}
              activeTurnId={activeTurnId}
              streaming={streaming}
              insertTokenRequest={explorerInsert}
              onSelectTurn={setActiveTurnId}
              onSubmitPrompt={handleSubmitPrompt}
              onStopStream={handleStopStream}
            />

            <ChartCanvas
              sessionId={sessionId}
              result={activeTurn?.result ?? null}
              inspectorOpen={inspectorOpen}
              onToggleInspector={() => setInspectorOpen((prev) => !prev)}
              onSwitchChartType={handleSwitchChartType}
              onPinToDashboard={handlePinToDashboard}
            />

            <SqlInspectorDrawer
              result={activeTurn?.result ?? null}
              open={inspectorOpen}
              onClose={() => setInspectorOpen(false)}
            />
          </main>
        ) : (
          <main className="flex min-w-0 flex-1 flex-col overflow-hidden p-4">
            <DashboardView
              sessionId={sessionId}
              profile={profile}
              manifest={dashboardManifest}
              insertTokenRequest={dashboardInsert}
              onManifestChange={setDashboardManifest}
              onDeepDiveToExplorer={handleDeepDiveToExplorer}
            />
          </main>
        )}
      </div>

      {/* BYOK Settings Modal */}
      {keyModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-5 shadow-xl">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-900">
                Bring Your Own API Key (Optional)
              </h3>
              <button
                type="button"
                onClick={() => setKeyModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mb-3 text-xs text-slate-500">
              Your key is stored only in browser <code className="font-mono">sessionStorage</code>{" "}
              and sent per request via <code className="font-mono">X-LLM-API-Key</code> (never
              persisted on the server). Leave blank to use the demo server key.
            </p>
            <form onSubmit={handleSaveApiKey} className="space-y-3">
              <input
                type="password"
                value={apiKeyDraft}
                onChange={(e) => setApiKeyDraft(e.target.value)}
                placeholder="AIza..., sk-..., or nvapi-..."
                className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
              />
              <div className="flex justify-between gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => {
                    setApiKeyDraft("");
                    setStoredApiKey("");
                    setHasCustomKey(false);
                    setKeyModalOpen(false);
                  }}
                  className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
                >
                  Clear Key
                </button>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => setKeyModalOpen(false)}
                    className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
                  >
                    Save for Session
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
