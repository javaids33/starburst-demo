import { BASE, getUser } from '../../shell/api';

/** Group-by options accepted by GET /api/v1/chargeback/report. */
export const GROUP_BY_OPTIONS = [
  { value: 'team', label: 'Team' },
  { value: 'team,user', label: 'Team, user' },
  { value: 'team,workload_type', label: 'Team, workload' },
  { value: 'team,catalog', label: 'Team, catalog' },
] as const;
export type GroupBy = (typeof GROUP_BY_OPTIONS)[number]['value'];

/** Label of the always-visible idle capacity row. */
export const UNALLOCATED_LABEL = 'Unallocated capacity';

export type ReportRow = {
  key: string;
  queries: number;
  cpu_s: number;
  scan_bytes: number;
  cost_usd: number;
  share_pct: number;
  budget_used_pct: number | null;
};

export type ReportTotals = { allocated: number; idle: number; cluster: number };

export type HiddenInternal = { teams: string[]; cost_usd: number; queries: number };

export type Report = { rows: ReportRow[]; totals: ReportTotals; allocate_idle?: boolean; hide_internal?: boolean; hidden?: HiddenInternal };

export type DrillQuery = {
  query_id: string;
  user: string | null;
  end_time: string | null;
  cpu_s: number | null;
  scan_bytes: number | null;
  cost_usd: number;
  sql?: string | null;
};

export type DrillUser = {
  user: string;
  queries: number;
  cpu_s: number;
  scan_bytes: number;
  cost_usd: number;
  items?: DrillQuery[];
};

export type Drill = { team: string; period: string; users: DrillUser[] };

type ApiAgg = { key: string; queries: number; cpu_s: number; scan_bytes: number; cost_usd: number };
type ApiTopQuery = {
  query_id: string;
  end_time?: string | null;
  user_name?: string | null;
  cost_total_usd?: number | null;
  sql?: string | null;
};

/** Raw payload of GET /chargeback/teams/{team}/drill. */
export type DrillPayload = {
  team: string;
  period: string;
  by_user?: ApiAgg[] | null;
  top_queries?: ApiTopQuery[] | null;
  users?: DrillUser[] | null;
};

/** Maps the API drill payload (by_user, top_queries) to the Drill the drawer renders. */
export function normalizeDrill(p: DrillPayload): Drill {
  if (p.users) return { team: p.team, period: p.period, users: p.users };
  const top = p.top_queries ?? [];
  const users: DrillUser[] = (p.by_user ?? []).map((u) => ({
    user: u.key,
    queries: u.queries,
    cpu_s: u.cpu_s,
    scan_bytes: u.scan_bytes,
    cost_usd: u.cost_usd,
    items: top
      .filter((q) => q.user_name === u.key)
      .map((q) => ({
        query_id: q.query_id,
        user: q.user_name ?? null,
        end_time: q.end_time ?? null,
        cpu_s: null,
        scan_bytes: null,
        cost_usd: q.cost_total_usd ?? 0,
        sql: q.sql ?? null,
      })),
  }));
  return { team: p.team, period: p.period, users };
}

export type SnapshotSummary = {
  id: number;
  period: string;
  generated_at: string;
  pricing_ids: number[];
};

export type Snapshot = SnapshotSummary & { payload: unknown };

export type Budget = 'success' | 'warn' | 'danger';

const PERIOD_RE = /^\d{4}-(0[1-9]|1[0-2])$/;

/** Current month as YYYY-MM in local time. */
export function currentPeriod(now: Date = new Date()): string {
  const m = String(now.getMonth() + 1).padStart(2, '0');
  return `${now.getFullYear()}-${m}`;
}

export function isValidPeriod(p: string): boolean {
  return PERIOD_RE.test(p);
}

export function isGroupBy(v: string): v is GroupBy {
  return GROUP_BY_OPTIONS.some((o) => o.value === v);
}

/** Budget colour: >= 100% danger, >= 80% warn, otherwise success. */
export function budgetTone(pct: number): Budget {
  if (pct >= 100) return 'danger';
  if (pct >= 80) return 'warn';
  return 'success';
}

/** Bar fill width, clamped to 0..100. */
export function budgetWidth(pct: number): number {
  if (Number.isNaN(pct)) return 0;
  return Math.min(100, Math.max(0, pct));
}

/**
 * Rows for the team table: API rows minus any idle row the API may have emitted,
 * followed by exactly one 'Unallocated capacity' row built from totals.idle.
 * With allocate_idle the idle cost is already inside each team's cost, so no idle row is added.
 */
export function displayRows(report: Report): ReportRow[] {
  const data = report.rows.filter((r) => !/^unallocated/i.test(r.key));
  if (report.allocate_idle) return data;
  const { idle, cluster } = report.totals;
  const idleRow: ReportRow = {
    key: UNALLOCATED_LABEL,
    queries: 0,
    cpu_s: 0,
    scan_bytes: 0,
    cost_usd: idle,
    share_pct: cluster > 0 ? (idle / cluster) * 100 : 0,
    budget_used_pct: null,
  };
  return [...data, idleRow];
}

export function reportQuery(period: string, groupBy: string, hideInternal = true): Record<string, string> {
  return { period, group_by: groupBy, hide_internal: String(hideInternal) };
}

/** Absolute URL of the CSV export for a period and grouping. */
export function csvUrl(period: string, groupBy: string, hideInternal = true): string {
  const qs = new URLSearchParams(reportQuery(period, groupBy, hideInternal));
  return `${BASE}/chargeback/report.csv?${qs.toString()}`;
}

/** Fetches the CSV export with the same identity header the JSON client sends. */
export async function fetchCsv(period: string, groupBy: string, hideInternal = true): Promise<Blob> {
  const headers: Record<string, string> = { Accept: 'text/csv' };
  const user = getUser();
  if (user) headers['X-Console-User'] = user;
  const res = await fetch(csvUrl(period, groupBy, hideInternal), { headers });
  if (!res.ok) throw new Error(`CSV export failed (${res.status})`);
  return res.blob();
}

/** Saves a blob as a file via a temporary object URL. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
