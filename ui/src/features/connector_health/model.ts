// Types and pure helpers for the connector health page (mirrors api/console_api/features/connector_health).

export interface ProbeRow {
  ts: string | null;
  ok: boolean;
  latency_ms: number | null;
  error: string | null;
}

export interface WindowStats {
  minutes: number;
  queries: number;
  failures_external: number;
  failures_user: number;
  rate: number;
  p95_wall_s: number | null;
}

export interface CatalogItem {
  catalog: string;
  opted_out: boolean;
  probe: ProbeRow | null;
  window: WindowStats;
}

export interface CatalogList {
  items: CatalogItem[];
  total: number;
}

export interface SeriesPoint {
  bucket: string;
  queries: number;
  failures_external: number;
  failures_user: number;
  rate: number;
  p95_wall_s: number | null;
}

export interface CatalogSeries {
  catalog: string;
  minutes: number;
  items: SeriesPoint[];
}

export const WINDOWS = [15, 60, 360, 1440] as const;
export const DEFAULT_WINDOW = 60;

export type HealthState = 'OK' | 'FAILED' | 'UNKNOWN';

/** Badge state from the latest probe: OK, FAILED, or UNKNOWN when no probe has run yet. */
export function healthState(probe: ProbeRow | null | undefined): HealthState {
  if (!probe) return 'UNKNOWN';
  return probe.ok ? 'OK' : 'FAILED';
}

/** External error rate as a percentage with one decimal; an em dash when there were no queries. */
export function fmtRate(rate: number, queries: number): string {
  if (!queries) return '\u2014';
  return `${(rate * 100).toFixed(1)}%`;
}

/** Tone for the error rate: none without traffic, bad above 5%, warn above 1%, ok otherwise. */
export function rateTone(rate: number, queries: number): 'none' | 'ok' | 'warn' | 'bad' {
  if (!queries) return 'none';
  if (rate > 0.05) return 'bad';
  if (rate > 0.01) return 'warn';
  return 'ok';
}

/** Failing probes first, then higher external error rate, then name. */
export function sortCatalogs(items: CatalogItem[]): CatalogItem[] {
  const rank = (c: CatalogItem) => (c.probe && !c.probe.ok ? 0 : 1);
  return [...items].sort(
    (a, b) =>
      rank(a) - rank(b) || b.window.rate - a.window.rate || a.catalog.localeCompare(b.catalog),
  );
}

export function seriesQueries(series: CatalogSeries | undefined): number[] {
  return (series?.items ?? []).map((p) => p.queries);
}
