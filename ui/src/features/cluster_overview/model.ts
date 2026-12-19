// Types and pure helpers for the cluster overview page (no React, unit-tested).

export type NodeRow = {
  node_id: string;
  http_uri: string;
  node_version: string;
  coordinator: boolean;
  state: string;
};

export type Summary = {
  version: string | null;
  /** seconds */
  uptime: number | null;
  uptime_text?: string | null;
  environment: string | null;
  coordinator: boolean;
  starting: boolean;
  active_nodes: number;
  running: number;
  queued: number;
  blocked: number;
  heap_used_bytes: number | null;
  heap_max_bytes: number | null;
  cpu_load: number | null;
  processors: number | null;
  nodes: NodeRow[];
};

export type Sample = {
  ts: string;
  up: boolean;
  active_nodes: number | null;
  running: number | null;
  queued: number | null;
  blocked: number | null;
  failed_1m: number | null;
  finished_1m: number | null;
  heap_used_bytes: number | null;
  heap_max_bytes: number | null;
  cpu_load: number | null;
};

export type History = { items: Sample[]; total: number; minutes: number };

export type LiveQuery = {
  query_id: string;
  state: string;
  user: string | null;
  source: string | null;
  query: string | null;
  resource_group_id: string[] | null;
  queued_time_ms: number | null;
  analysis_time_ms: number | null;
  planning_time_ms: number | null;
  created: string | null;
  started: string | null;
};

export type LiveList = { items: LiveQuery[]; total: number };

export const RANGES = [
  { label: '15m', minutes: 15 },
  { label: '1h', minutes: 60 },
  { label: '6h', minutes: 360 },
  { label: '24h', minutes: 1440 },
] as const;

export type ChartRow = {
  t: string;
  running: number | null;
  queued: number | null;
  heap_used: number | null;
  heap_max: number | null;
};

/** Sample rows shaped for TimeSeriesChart. Down samples keep null values so the chart shows a gap. */
export function chartRows(items: Sample[], locale?: string): ChartRow[] {
  return items.map((s) => {
    const d = new Date(s.ts);
    const up = s.up;
    return {
      t: Number.isNaN(d.getTime())
        ? s.ts
        : d.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit', hour12: false }),
      running: up ? s.running : null,
      queued: up ? s.queued : null,
      heap_used: up ? s.heap_used_bytes : null,
      heap_max: up ? s.heap_max_bytes : null,
    };
  });
}

const TRINO_TS = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(\.\d+)?\s*(UTC|Z)?$/;

/** Trino prints timestamps as '2026-12-19 01:28:45.220 UTC'. Returns epoch ms or null. */
export function parseTrinoTs(value: string | null | undefined): number | null {
  if (!value) return null;
  const m = TRINO_TS.exec(value.trim());
  if (!m) {
    const t = Date.parse(value);
    return Number.isNaN(t) ? null : t;
  }
  const frac = (m[3] ?? '.000').slice(0, 4).padEnd(4, '0');
  const t = Date.parse(`${m[1]}T${m[2]}${frac}Z`);
  return Number.isNaN(t) ? null : t;
}

/** Query text shortened for a table cell. */
export function sqlPreview(sql: string | null | undefined, max = 120): string {
  if (!sql) return '';
  const one = sql.replace(/\s+/g, ' ').trim();
  return one.length > max ? `${one.slice(0, max - 1)}\u2026` : one;
}

/** Trino UI link from the public Trino URL in /settings/public. */
export function trinoUiHref(publicTrinoUrl: string | null | undefined): string | null {
  if (!publicTrinoUrl) return null;
  return `${publicTrinoUrl.replace(/\/+$/, '')}/ui`;
}

export function killErrorMessage(status: number, message: string): string {
  if (status === 403) return 'Only Trino Console admins can kill queries.';
  if (status === 404) return 'That query already finished.';
  return message || 'Kill failed.';
}
