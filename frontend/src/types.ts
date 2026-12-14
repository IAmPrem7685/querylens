export type ChartType =
  | "bar"
  | "line"
  | "scatter"
  | "pie"
  | "histogram"
  | "heatmap"
  | "kpi"
  | "table";

export interface ColumnProfile {
  name: string;
  original_name?: string | null;
  data_type: string;
  nullable: boolean;
  null_count: number;
  null_pct: number;
  distinct_count: number;
  min_value?: string | number | null;
  max_value?: string | number | null;
  sample_values: unknown[];
}

export interface TableProfile {
  name: string;
  source_name?: string | null;
  row_count: number;
  columns: ColumnProfile[];
}

export interface DatabaseProfile {
  source_type: "excel" | "csv" | "sqlite" | "postgres" | "mixed";
  source_label: string;
  tables: TableProfile[];
}

export interface SessionResponse {
  session_id: string;
  profile: DatabaseProfile;
  suggested_prompts: string[];
}

export interface ChartSpec {
  chart_type: ChartType;
  x_column?: string | null;
  y_columns: string[];
  color_column?: string | null;
  title: string;
  x_label?: string | null;
  y_label?: string | null;
  sort_by?: string | null;
  insight_summary: string;
}

export interface RetryAttempt {
  attempt: number;
  stage: "validation" | "execution";
  sql: string;
  error: string;
}

export interface PlotlyFigure {
  data: Record<string, unknown>[];
  layout: Record<string, unknown>;
}

export interface QueryResultPayload {
  intent: "analytics" | "clarify" | "out_of_scope";
  clarification_message?: string | null;
  sql_query?: string | null;
  sql_reasoning?: string | null;
  chart_spec?: ChartSpec | null;
  plotly_figure?: PlotlyFigure | null;
  insight_summary?: string | null;
  result_columns: string[];
  result_rows: Record<string, unknown>[];
  row_count: number;
  retry_count: number;
  retry_history: RetryAttempt[];
  execution_time_ms?: number | null;
}

export interface TraceStep {
  node: string;
  label: string;
  status: "running" | "done" | "retry" | "error";
  detail?: string;
}

export interface ChatTurn {
  id: string;
  prompt: string;
  status: "streaming" | "done" | "error";
  traceSteps: TraceStep[];
  liveSql?: string | null;
  retries: RetryAttempt[];
  result?: QueryResultPayload;
  error?: string;
}
