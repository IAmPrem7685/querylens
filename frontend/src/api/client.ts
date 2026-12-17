import type {
  ActiveFilter,
  ChartSpec,
  ChartType,
  DashboardManifest,
  DashboardPatchOp,
  DashboardPersona,
  DashboardWidget,
  FilterDefinition,
  GlossaryResponse,
  PlotlyFigure,
  QueryResultPayload,
  RetryAttempt,
  SemanticNote,
  SessionResponse,
  SpikeExplanation,
  TablePreviewResponse,
} from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") || "";
export const API_KEY_STORAGE_KEY = "querylens_llm_api_key";

export function getStoredApiKey(): string {
  try {
    return sessionStorage.getItem(API_KEY_STORAGE_KEY)?.trim() || "";
  } catch {
    return "";
  }
}

export function setStoredApiKey(key: string): void {
  try {
    const trimmed = key.trim();
    if (trimmed) {
      sessionStorage.setItem(API_KEY_STORAGE_KEY, trimmed);
    } else {
      sessionStorage.removeItem(API_KEY_STORAGE_KEY);
    }
  } catch {
    // ignore storage restriction
  }
}

function getByokHeaders(): Record<string, string> {
  const key = getStoredApiKey();
  return key ? { "X-LLM-API-Key": key } : {};
}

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

async function readSseStream(
  res: Response,
  onEvent: (eventName: string, payload: unknown) => void
): Promise<void> {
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
    onEvent(eventName, parsed);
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

export async function uploadDataset(file: File): Promise<SessionResponse> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/sessions/upload`, {
    method: "POST",
    body: form,
  });
  return handleJson<SessionResponse>(res);
}

export async function loadSampleDataset(
  sampleName: "sales" | "ecommerce" | "enterprise_saas"
): Promise<SessionResponse> {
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
    headers: { "Content-Type": "application/json", ...getByokHeaders() },
    body: JSON.stringify({ session_id: sessionId, prompt }),
    signal,
  });

  await readSseStream(res, (eventName, parsed) => {
    const data = parsed as Record<string, unknown>;
    switch (eventName) {
      case "node_start":
        handlers.onNodeStart(data as { node: string; label: string });
        break;
      case "sql_generated":
        handlers.onSqlGenerated(data as { sql_query: string; sql_reasoning?: string; attempt: number });
        break;
      case "retry_triggered":
        handlers.onRetryTriggered(
          data as { stage: "validation" | "execution"; attempt: number; error: string; failed_sql: string }
        );
        break;
      case "result_ready":
        handlers.onResultReady(data as unknown as QueryResultPayload);
        break;
      case "error":
        handlers.onError(
          data as { message: string; sql_query?: string; retry_count?: number; retry_history?: RetryAttempt[] }
        );
        break;
      default:
        break;
    }
  });
}

// --- V2 Dashboard Studio API ---

export interface DashboardStreamHandlers {
  onPlanReady?: (data: {
    title: string;
    description: string;
    planned_widgets: Array<{
      id: string;
      title: string;
      kind: "kpi" | "chart";
      col_span: 3 | 4 | 6 | 12;
    }>;
  }) => void;
  onPatchClassified?: (data: DashboardPatchOp) => void;
  onWidgetStarted?: (data: { id: string; title: string; kind: "kpi" | "chart"; col_span: 3 | 4 | 6 | 12 }) => void;
  onWidgetReady?: (data: DashboardWidget) => void;
  onWidgetFailed?: (data: { id: string; title: string; error: string; retry_count: number }) => void;
  onWidgetRemoved?: (data: { target_widget_id: string }) => void;
  onFilterAdded?: (data: { filters: FilterDefinition[] }) => void;
  onDashboardReady: (data: DashboardManifest) => void;
  onError: (data: { message: string }) => void;
}

function dispatchDashboardEvent(
  eventName: string,
  parsed: unknown,
  handlers: DashboardStreamHandlers
): void {
  const data = parsed as Record<string, unknown>;
  switch (eventName) {
    case "plan_ready":
      handlers.onPlanReady?.(data as never);
      break;
    case "patch_classified":
      handlers.onPatchClassified?.(data as unknown as DashboardPatchOp);
      break;
    case "widget_started":
      handlers.onWidgetStarted?.(data as never);
      break;
    case "widget_ready":
      handlers.onWidgetReady?.(data as unknown as DashboardWidget);
      break;
    case "widget_failed":
      handlers.onWidgetFailed?.(data as never);
      break;
    case "widget_removed":
      handlers.onWidgetRemoved?.(data as never);
      break;
    case "filter_added":
      handlers.onFilterAdded?.(data as never);
      break;
    case "dashboard_ready":
      handlers.onDashboardReady(data as unknown as DashboardManifest);
      break;
    case "error":
      handlers.onError(data as { message: string });
      break;
    default:
      break;
  }
}

export async function streamDashboardGenerate(
  sessionId: string,
  prompt: string,
  persona: DashboardPersona,
  handlers: DashboardStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/dashboard/generate/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getByokHeaders() },
    body: JSON.stringify({ session_id: sessionId, prompt, persona }),
    signal,
  });
  await readSseStream(res, (ev, data) => dispatchDashboardEvent(ev, data, handlers));
}

export async function streamDashboardAuto(
  sessionId: string,
  persona: DashboardPersona,
  handlers: DashboardStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/dashboard/auto/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getByokHeaders() },
    body: JSON.stringify({ session_id: sessionId, persona }),
    signal,
  });
  await readSseStream(res, (ev, data) => dispatchDashboardEvent(ev, data, handlers));
}

export async function streamDashboardEdit(
  sessionId: string,
  instruction: string,
  handlers: DashboardStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/dashboard/edit/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getByokHeaders() },
    body: JSON.stringify({ session_id: sessionId, instruction }),
    signal,
  });
  await readSseStream(res, (ev, data) => dispatchDashboardEvent(ev, data, handlers));
}

export async function applyDashboardFilter(
  sessionId: string,
  activeFilters: ActiveFilter[],
  signal?: AbortSignal
): Promise<{
  manifest: DashboardManifest;
  refreshed_widget_ids: string[];
  elapsed_ms: number;
  llm_tokens: number;
}> {
  const res = await fetch(`${API_BASE}/api/dashboard/filter`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, active_filters: activeFilters }),
    signal,
  });
  return handleJson(res);
}

export async function pinExplorerChart(payload: {
  session_id: string;
  title?: string;
  sql_query: string;
  chart_spec: ChartSpec;
  plotly_figure?: PlotlyFigure | null;
  insight_summary?: string | null;
  result_columns: string[];
  result_rows: Record<string, unknown>[];
  row_count: number;
}): Promise<{ manifest: DashboardManifest; pinned_widget: DashboardWidget }> {
  const res = await fetch(`${API_BASE}/api/dashboard/pin`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson(res);
}

export async function rechartDashboardWidget(
  sessionId: string,
  widgetId: string,
  chartType: ChartType
): Promise<{ widget: DashboardWidget; manifest: DashboardManifest }> {
  const res = await fetch(`${API_BASE}/api/dashboard/widget/rechart`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, widget_id: widgetId, chart_type: chartType }),
  });
  return handleJson(res);
}

export async function explainDashboardPoint(
  sessionId: string,
  widgetId: string,
  selectedX: string,
  xColumn?: string,
  metricColumn?: string
): Promise<SpikeExplanation> {
  const res = await fetch(`${API_BASE}/api/dashboard/explain-point`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getByokHeaders() },
    body: JSON.stringify({
      session_id: sessionId,
      widget_id: widgetId,
      selected_x: selectedX,
      x_column: xColumn,
      metric_column: metricColumn,
    }),
  });
  return handleJson<SpikeExplanation>(res);
}

export async function deepDiveDashboardWidget(
  sessionId: string,
  widgetId: string
): Promise<{ prompt: string; result: QueryResultPayload }> {
  const res = await fetch(`${API_BASE}/api/dashboard/deep-dive`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, widget_id: widgetId }),
  });
  return handleJson(res);
}

// --- V2.1 Schema Explorer Pro & Business Glossary ---

export async function fetchTablePreview(
  sessionId: string,
  tableName: string,
  limit = 10
): Promise<TablePreviewResponse> {
  const encodedTable = encodeURIComponent(tableName);
  const res = await fetch(
    `${API_BASE}/api/sessions/${sessionId}/tables/${encodedTable}/preview?limit=${limit}`
  );
  return handleJson<TablePreviewResponse>(res);
}

export async function fetchGlossary(sessionId: string): Promise<SemanticNote[]> {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}/glossary`);
  const data = await handleJson<GlossaryResponse>(res);
  return data.notes;
}

export async function upsertSemanticNote(
  sessionId: string,
  note: SemanticNote
): Promise<SemanticNote[]> {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}/glossary`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(note),
  });
  const data = await handleJson<GlossaryResponse>(res);
  return data.notes;
}

export async function deleteSemanticNote(
  sessionId: string,
  targetKey: string
): Promise<SemanticNote[]> {
  const encodedKey = encodeURIComponent(targetKey);
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}/glossary/${encodedKey}`, {
    method: "DELETE",
  });
  const data = await handleJson<GlossaryResponse>(res);
  return data.notes;
}
