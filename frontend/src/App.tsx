import { useRef, useState } from "react";
import {
  connectDatabase,
  loadSampleDataset,
  rechartSessionResult,
  streamAnalyticsQuery,
  uploadDataset,
} from "./api/client";
import { ChartCanvas } from "./components/ChartCanvas";
import { ChatPanel } from "./components/ChatPanel";
import { DataSourcePanel } from "./components/DataSourcePanel";
import { SqlInspectorDrawer } from "./components/SqlInspectorDrawer";
import type { ChartSpec, ChatTurn, DatabaseProfile, SessionResponse } from "./types";

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [profile, setProfile] = useState<DatabaseProfile | null>(null);
  const [suggestedPrompts, setSuggestedPrompts] = useState<string[]>([]);
  const [sourceLoading, setSourceLoading] = useState(false);
  const [sourceError, setSourceError] = useState<string | null>(null);

  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const applySession = (resp: SessionResponse) => {
    abortRef.current?.abort();
    setSessionId(resp.session_id);
    setProfile(resp.profile);
    setSuggestedPrompts(resp.suggested_prompts);
    setTurns([]);
    setActiveTurnId(null);
    setInspectorOpen(false);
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

  const handleLoadSample = async (sample: "sales" | "ecommerce") => {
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

  const activeTurn =
    turns.find((t) => t.id === activeTurnId) ??
    [...turns].reverse().find((t) => t.result != null) ??
    null;

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-slate-100">
      <DataSourcePanel
        profile={profile}
        loading={sourceLoading}
        error={sourceError}
        onUploadFile={handleUploadFile}
        onLoadSample={handleLoadSample}
        onConnectUri={handleConnectUri}
      />

      <main className="flex min-w-0 flex-1 flex-col gap-3 overflow-hidden p-4">
        <ChatPanel
          hasSession={Boolean(sessionId)}
          sourceLabel={profile?.source_label ?? null}
          suggestedPrompts={suggestedPrompts}
          turns={turns}
          activeTurnId={activeTurnId}
          streaming={streaming}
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
        />

        <SqlInspectorDrawer
          result={activeTurn?.result ?? null}
          open={inspectorOpen}
          onClose={() => setInspectorOpen(false)}
        />
      </main>
    </div>
  );
}
