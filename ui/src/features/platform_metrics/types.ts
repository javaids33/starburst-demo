/** Shapes returned by /api/v1/platform_metrics. Fields are optional where the API degrades (metric `error`). */
export interface MetricInfo {
  id: string;
  title: string;
  definition: string;
  source: string;
  error?: string;
  seeded?: boolean;
  seeded_hours?: number;
  live_hours?: number;
  note?: string | null;
}
export type Metric<T = Record<string, unknown>> = MetricInfo & Partial<T>;

export interface PlaneResponse {
  tab: string;
  window: { days: number; since: string; bucket: 'hour' | 'day' };
  metrics: Record<string, Metric<any>>; // eslint-disable-line @typescript-eslint/no-explicit-any
  history?: { hours: number; seeded_hours: number; live_hours: number };
}

export interface Point {
  t: string;
  simulated?: boolean;
  [k: string]: string | number | boolean | null | undefined;
}

export interface Status {
  events: { hours: number; first: string | null; last: string | null; queries: number; pending: number };
  capacity: { hours: number; seeded_hours: number; live_hours: number; first: string | null; last: string | null };
}

export type TabId = 'query' | 'capacity' | 'governance' | 'cross';
