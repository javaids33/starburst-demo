// Types and pure helpers for the "Direct connections" tab (mirrors api .../connector_health/direct.py).

export type PushdownStatus =
  | 'pushed'
  | 'unpushed_filter'
  | 'unpushed_aggregation'
  | 'unpushed_join'
  | 'full_scan'
  | 'no_scan'
  | 'unavailable';

export interface ScanVerdict {
  table: string;
  filter: 'pushed' | 'partial' | 'residual' | 'none';
  aggregation: 'pushed' | 'residual' | 'none';
  limit: 'pushed' | 'residual' | 'none';
  join_in_trino: boolean;
}

export interface Pushdown {
  status: PushdownStatus;
  issues: string[];
  scans: ScanVerdict[];
  error?: string;
  cached?: boolean;
  explained_at?: string;
}

export interface HeavyQuery extends Record<string, unknown> {
  query_id: string;
  user: string | null;
  team: string;
  tool: string;
  rows: number;
  bytes: number;
  output_rows: number | null;
  wall_s: number | null;
  end_time: string | null;
  query_type: string | null;
  sql: string;
  repeats: number;
  shape_rows: number;
  pushdown: Pushdown | null;
  pushdown_label: string;
}

export interface TeamLoad extends Record<string, unknown> {
  team: string;
  queries: number;
  rows: number;
  bytes: number;
}
export interface ToolLoad extends Record<string, unknown> {
  tool: string;
  queries: number;
  rows: number;
  bytes: number;
}

export interface Suggestion {
  kind: string;
  text: string;
}

export interface DirectCatalog {
  catalog: string;
  connector: string;
  queries: number;
  rows: number;
  bytes: number;
  teams: TeamLoad[];
  tools: ToolLoad[];
  heaviest: HeavyQuery[];
  pushdown_summary: { analysed: number; by_status: Record<string, number>; unpushed: number };
  suggestions: Suggestion[];
}

export interface DirectOverview {
  window_minutes: number;
  top: number;
  items: DirectCatalog[];
  total: number;
}

export const DIRECT_WINDOWS = [60, 360, 1440, 10080] as const;
export const DEFAULT_DIRECT_WINDOW = 1440;

export function windowLabel(minutes: number): string {
  if (minutes >= 1440) return `${minutes / 1440} d`;
  return minutes >= 60 ? `${minutes / 60} h` : `${minutes} min`;
}

export type PushTone = 'success' | 'danger' | 'warn' | 'muted';

export function pushdownTone(status: PushdownStatus | null | undefined): PushTone {
  switch (status) {
    case 'pushed':
      return 'success';
    case 'unpushed_filter':
    case 'unpushed_aggregation':
    case 'unpushed_join':
      return 'danger';
    case 'full_scan':
      return 'warn';
    default:
      return 'muted';
  }
}

export function pushdownText(status: PushdownStatus | null | undefined): string {
  switch (status) {
    case 'pushed':
      return 'Pushed down';
    case 'unpushed_filter':
      return 'Filter in Trino';
    case 'unpushed_aggregation':
      return 'Aggregation in Trino';
    case 'unpushed_join':
      return 'Join in Trino';
    case 'full_scan':
      return 'No predicate';
    case 'no_scan':
      return 'No source scan';
    default:
      return 'Not analysed';
  }
}

/** Share of `part` in `total` as a whole percent (0 when total is 0). */
export function sharePct(part: number, total: number): number {
  return total > 0 ? Math.round((part / total) * 100) : 0;
}

/** "3 of 5 heaviest queries not pushed down", or a dash when nothing was analysed. */
export function unpushedLine(s: DirectCatalog['pushdown_summary']): string {
  if (!s.analysed) return '—';
  return `${s.unpushed} of ${s.analysed}`;
}
