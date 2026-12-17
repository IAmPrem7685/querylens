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

// --- V2 Dashboard Studio Types ---

export type DashboardPersona = "executive" | "product" | "operations";

export type FilterType = "date_range" | "categorical" | "numeric_range";

export interface FilterDefinition {
  id: string;
  table: string;
  column: string;
  filter_type: FilterType;
  label: string;
  options: unknown[];
  min_val?: string | number | null;
  max_val?: string | number | null;
}

export interface ActiveFilter {
  table: string;
  column: string;
  filter_type: FilterType;
  values: unknown[];
  min_val?: string | number | null;
  max_val?: string | number | null;
  source: "global" | "cross_filter";
}

export interface DashboardWidget {
  id: string;
  title: string;
  kind: "kpi" | "chart";
  col_span: 3 | 4 | 6 | 12;
  base_sql?: string | null;
  effective_sql?: string | null;
  bound_tables: string[];
  chart_spec?: ChartSpec | null;
  plotly_figure?: PlotlyFigure | null;
  kpi_value?: string | number | null;
  kpi_delta?: string | null;
  insight_summary?: string | null;
  result_columns: string[];
  result_rows: Record<string, unknown>[];
  row_count: number;
  retry_count: number;
  error?: string | null;
  loading?: boolean;
}

export interface DashboardManifest {
  dashboard_id: string;
  title: string;
  description: string;
  persona: string;
  filters: FilterDefinition[];
  active_filters: ActiveFilter[];
  widgets: DashboardWidget[];
}

export interface DashboardPatchOp {
  action: "add_widget" | "modify_widget" | "remove_widget" | "add_filter" | "regenerate_all";
  target_widget_id?: string | null;
  instruction: string;
  filter_column?: string | null;
}

export interface DriverContribution {
  dimension: string;
  value: string;
  baseline_value: number;
  selected_value: number;
  delta: number;
  pct_impact: number;
}

export interface SpikeExplanation {
  selected_x: string;
  metric_column: string;
  selected_metric_value: number;
  baseline_metric_value: number;
  delta: number;
  pct_change?: number | null;
  drivers: DriverContribution[];
  narrative: string;
}

// --- V2.1 Schema Explorer Pro & Business Glossary ---

export type SemanticNoteTargetType = "table" | "column" | "metric";

export interface SemanticNote {
  target_type: SemanticNoteTargetType;
  target_key: string;
  description: string;
  synonyms: string[];
}

export interface TablePreviewResponse {
  table_name: string;
  total_rows: number;
  columns: string[];
  rows: Record<string, unknown>[];
}

export interface GlossaryResponse {
  notes: SemanticNote[];
}
