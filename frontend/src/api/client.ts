import type { ChartSpec, PlotlyFigure, QueryResultPayload, RetryAttempt, SessionResponse } from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") || "";

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export async function uploadDataset(file: File): Promise<SessionResponse> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/sessions/upload`, {
    method: "POST",
    body: form,
  });
  return handleJson<SessionResponse>(res);
}

export async function loadSampleDataset(sampleName: "sales" | "ecommerce"): Promise<SessionResponse> {
  const res = await fetch(`${API_BASE}/api/sessions/sample/${sampleName}`, {
    method: "POST",
  });
  return handleJson<SessionResponse>(res);
}

export async function connectDatabase(uri: string, schema = "public"): Promise<SessionResponse> {
  const res = await fetch(`${API_BASE}/api/sessions/connect`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uri, schema }),
  });
  return handleJson<SessionResponse>(res);
}

export async function rechartSessionResult(
  sessionId: string,
  chartSpec: ChartSpec
): Promise<{ chart_spec: ChartSpec; plotly_figure: PlotlyFigure }> {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}/rechart`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chart_spec: chartSpec }),
  });
  return handleJson<{ chart_spec: ChartSpec; plotly_figure: PlotlyFigure }>(res);
}

export function getExportCsvUrl(sessionId: string): string {
  return `${API_BASE}/api/sessions/${sessionId}/export.csv`;
}

export interface StreamHandlers {
  onNodeStart: (data: { node: string; label: string }) => void;
  onSqlGenerated: (data: { sql_query: string; sql_reasoning?: string; attempt: number }) => void;
  onRetryTriggered: (data: { stage: "validation" | "execution"; attempt: number; error: string; failed_sql: string }) => void;
  onResultReady: (data: QueryResultPayload) => void;
  onError: (data: { message: string; sql_query?: string; retry_count?: number; retry_history?: RetryAttempt[] }) => void;
}

export async function streamAnalyticsQuery(
  sessionId: string,
  prompt: string,
  handlers: StreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/query/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, prompt }),
    signal,
  });

  if (!res.ok || !res.body) {
    let detail = `Stream request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const dispatchFrame = (frame: string) => {
    const trimmed = frame.trim();
    if (!trimmed) return;
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of trimmed.split(/\r?\n/)) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length === 0) return;
    const parsed = JSON.parse(dataLines.join("\n"));

    switch (eventName) {
      case "node_start":
        handlers.onNodeStart(parsed);
        break;
      case "sql_generated":
        handlers.onSqlGenerated(parsed);
        break;
      case "retry_triggered":
        handlers.onRetryTriggered(parsed);
        break;
      case "result_ready":
        handlers.onResultReady(parsed);
        break;
      case "error":
        handlers.onError(parsed);
        break;
      default:
        break;
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (value) {
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        dispatchFrame(frame);
      }
    }
    if (done) break;
  }

  if (buffer.trim()) {
    dispatchFrame(buffer);
  }
}
