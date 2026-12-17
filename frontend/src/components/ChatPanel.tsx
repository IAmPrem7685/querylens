import { useEffect, useRef, useState } from "react";
import { MessageSquare, Send, Sparkles, Square } from "lucide-react";
import type { ChatTurn } from "../types";
import { AgentTraceStepper } from "./AgentTraceStepper";

interface ChatPanelProps {
  hasSession: boolean;
  sourceLabel?: string | null;
  suggestedPrompts: string[];
  turns: ChatTurn[];
  activeTurnId: string | null;
  streaming: boolean;
  insertTokenRequest?: { id: number; token: string } | null;
  onSelectTurn: (turnId: string) => void;
  onSubmitPrompt: (prompt: string) => Promise<void>;
  onStopStream: () => void;
}

export function ChatPanel({
  hasSession,
  sourceLabel,
  suggestedPrompts,
  turns,
  activeTurnId,
  streaming,
  insertTokenRequest,
  onSelectTurn,
  onSubmitPrompt,
  onStopStream,
}: ChatPanelProps) {
  const [input, setInput] = useState("");
  const [showSuggestions, setShowSuggestions] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const lastConsumedTokenIdRef = useRef<number | null>(null);

  useEffect(() => {
    if (
      !insertTokenRequest?.token ||
      !hasSession ||
      lastConsumedTokenIdRef.current === insertTokenRequest.id
    ) {
      return;
    }
    lastConsumedTokenIdRef.current = insertTokenRequest.id;
    setInput((prev) => {
      const prefix = prev ? (/\s$/.test(prev) ? prev : `${prev} `) : "";
      return `${prefix}${insertTokenRequest.token}`;
    });
    window.requestAnimationFrame(() => inputRef.current?.focus());
  }, [insertTokenRequest, hasSession]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || !hasSession || streaming) return;
    setInput("");
    setShowSuggestions(false);
    await onSubmitPrompt(trimmed);
  };

  const suggestionsVisible =
    hasSession && suggestedPrompts.length > 0 && (turns.length === 0 || showSuggestions);

  return (
    <div className="flex flex-col gap-3">
      {/* Suggested starter questions tailored to the selected database */}
      {suggestionsVisible && (
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
          <div className="mb-2.5 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
              <Sparkles className="h-3.5 w-3.5 text-blue-600" />
              Suggested Questions{sourceLabel ? ` for ${sourceLabel}` : ""}
            </div>
            {turns.length > 0 && (
              <button
                type="button"
                onClick={() => setShowSuggestions(false)}
                className="text-[11px] font-medium text-slate-400 hover:text-slate-600"
              >
                Hide
              </button>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {suggestedPrompts.map((prompt) => (
              <button
                key={prompt}
                type="button"
                disabled={streaming}
                onClick={() => {
                  setShowSuggestions(false);
                  void onSubmitPrompt(prompt);
                }}
                className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-700 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 disabled:opacity-50"
              >
                {prompt}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Conversation history + live streaming trace */}
      {turns.length > 0 && (
        <div className="max-h-60 space-y-2.5 overflow-y-auto pr-1">
          {turns.map((turn) => {
            const isActive = turn.id === activeTurnId;
            return (
              <div
                key={turn.id}
                onClick={() => onSelectTurn(turn.id)}
                className={`cursor-pointer rounded-xl border bg-white p-3 transition ${
                  isActive
                    ? "border-blue-400 ring-2 ring-blue-100"
                    : "border-slate-200 hover:border-slate-300"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-2">
                    <MessageSquare className="mt-0.5 h-3.5 w-3.5 shrink-0 text-blue-600" />
                    <p className="text-xs font-semibold text-slate-800">{turn.prompt}</p>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      turn.status === "streaming"
                        ? "bg-blue-50 text-blue-700"
                        : turn.status === "error"
                          ? "bg-rose-50 text-rose-700"
                          : "bg-emerald-50 text-emerald-700"
                    }`}
                  >
                    {turn.status === "streaming"
                      ? "Running"
                      : turn.status === "error"
                        ? "Failed"
                        : turn.result?.intent === "analytics"
                          ? `${turn.result.row_count} rows`
                          : turn.result?.intent ?? "Done"}
                  </span>
                </div>

                {(turn.status === "streaming" || turn.retries.length > 0) && (
                  <div className="mt-2">
                    <AgentTraceStepper
                      steps={turn.traceSteps}
                      retries={turn.retries}
                      liveSql={turn.status === "streaming" ? turn.liveSql : null}
                    />
                  </div>
                )}

                {turn.result?.clarification_message && (
                  <p className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
                    {turn.result.clarification_message}
                  </p>
                )}

                {turn.error && (
                  <p className="mt-2 rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700">
                    {turn.error}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Prompt input bar */}
      <form
        onSubmit={handleSubmit}
        className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white p-2 shadow-xs focus-within:border-blue-500 focus-within:ring-2 focus-within:ring-blue-100"
      >
        {hasSession && turns.length > 0 && suggestedPrompts.length > 0 && (
          <button
            type="button"
            onClick={() => setShowSuggestions((prev) => !prev)}
            title="Show suggested questions for this database"
            className={`flex shrink-0 items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              showSuggestions
                ? "border-blue-300 bg-blue-50 text-blue-700"
                : "border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100"
            }`}
          >
            <Sparkles className="h-3.5 w-3.5" />
            Ideas
          </button>
        )}
        <input
          ref={inputRef}
          type="text"
          value={input}
          disabled={!hasSession}
          onChange={(e) => setInput(e.target.value)}
          placeholder={
            hasSession
              ? "Ask a question or refine the chart (e.g., 'now filter to Q3')..."
              : "Load a sample dataset or upload a file on the left to start..."
          }
          className="flex-1 bg-transparent px-2 py-1.5 text-sm text-slate-800 placeholder:text-slate-400 focus:outline-none disabled:cursor-not-allowed"
        />
        {streaming ? (
          <button
            type="button"
            onClick={onStopStream}
            className="flex items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-rose-700"
          >
            <Square className="h-3.5 w-3.5 fill-current" />
            Stop
          </button>
        ) : (
          <button
            type="submit"
            disabled={!hasSession || !input.trim()}
            className="flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-300"
          >
            <Send className="h-3.5 w-3.5" />
            Analyze
          </button>
        )}
      </form>
    </div>
  );
}
