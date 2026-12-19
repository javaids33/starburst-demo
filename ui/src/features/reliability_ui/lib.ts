import type { Check, CheckSummary, SlaStatus, TopTable } from './api';

export type Tone = 'success' | 'warn' | 'danger';
/** >= 90 healthy, >= 70 watch, below that unhealthy. */
export function scoreTone(score: number): Tone {
  if (score >= 90) return 'success';
  if (score >= 70) return 'warn';
  return 'danger';
}

export const CHECK_KINDS = [
  'row_count_min',
  'row_count_between',
  'non_empty',
  'null_pct_max',
  'unique',
  'range',
  'scalar_threshold',
  'custom_sql',
] as const;
export type CheckKind = (typeof CHECK_KINDS)[number];

export interface ParamField {
  key: string;
  label: string;
  kind: 'number' | 'text' | 'op';
  optional?: boolean;
}
export const KIND_FIELDS: Record<CheckKind, ParamField[]> = {
  row_count_min: [{ key: 'min', label: 'Min rows', kind: 'number' }],
  row_count_between: [
    { key: 'min', label: 'Min rows', kind: 'number' },
    { key: 'max', label: 'Max rows', kind: 'number' },
  ],
  non_empty: [],
  null_pct_max: [
    { key: 'column', label: 'Column', kind: 'text' },
    { key: 'max_pct', label: 'Max null %', kind: 'number' },
  ],
  unique: [{ key: 'column', label: 'Column', kind: 'text' }],
  range: [
    { key: 'column', label: 'Column', kind: 'text' },
    { key: 'min', label: 'Min', kind: 'number', optional: true },
    { key: 'max', label: 'Max', kind: 'number', optional: true },
  ],
  scalar_threshold: [
    { key: 'op', label: 'Operator', kind: 'op' },
    { key: 'value', label: 'Value', kind: 'number' },
  ],
  custom_sql: [],
};
export const OPS = ['lt', 'lte', 'gt', 'gte', 'eq', 'ne'];

/** Build the POST /quality_checks/checks body from form state; returns an error string when invalid. */
export function buildCheckBody(f: {
  fqn: string;
  name: string;
  kind: CheckKind;
  values: Record<string, string>;
  sql: string;
  severity: string;
  cron: string;
  trigger_on_write: boolean;
}): { body?: Record<string, unknown>; error?: string } {
  const fqn = f.fqn.trim().toLowerCase();
  if (fqn.split('.').filter(Boolean).length !== 3) return { error: 'Table must be catalog.schema.table' };
  if (!f.name.trim()) return { error: 'Name is required' };
  const params: Record<string, unknown> = {};
  for (const fld of KIND_FIELDS[f.kind]) {
    const v = (f.values[fld.key] ?? '').trim();
    if (!v) {
      if (fld.optional) continue;
      return { error: `${fld.label} is required` };
    }
    if (fld.kind === 'number') {
      if (Number.isNaN(Number(v))) return { error: `${fld.label} must be a number` };
      params[fld.key] = Number(v);
    } else params[fld.key] = v;
  }
  if (f.kind === 'range' && params.min == null && params.max == null) return { error: 'Range needs a min and/or max' };
  if ((f.kind === 'custom_sql' || f.kind === 'scalar_threshold') && !f.sql.trim()) return { error: 'SQL is required' };
  const body: Record<string, unknown> = {
    fqn,
    name: f.name.trim(),
    kind: f.kind,
    params,
    severity: f.severity,
    trigger_on_write: f.trigger_on_write,
    enabled: true,
  };
  if (f.kind === 'custom_sql' || f.kind === 'scalar_threshold') body.sql = f.sql.trim();
  if (f.cron.trim()) body.cron = f.cron.trim();
  return { body };
}

export interface FocusRow extends TopTable {
  [k: string]: unknown;
  sla: string | null;
  checks: number;
  failing: number;
  covered: boolean;
}

/** Join usage ranking with SLA status and check summary (client side). */
export function joinFocus(top: TopTable[], sla: SlaStatus[], summary: CheckSummary[], slaFqns?: Set<string>): FocusRow[] {
  const slaBy = new Map(sla.map((s) => [s.fqn, s.state]));
  const sumBy = new Map(summary.map((s) => [s.fqn, s]));
  return top.map((t) => {
    const s = slaBy.get(t.fqn) ?? (slaFqns?.has(t.fqn) ? 'unknown' : null);
    const c = sumBy.get(t.fqn);
    return { ...t, sla: s, checks: c?.checks ?? 0, failing: c?.failing ?? 0, covered: s != null && (c?.checks ?? 0) > 0 };
  });
}

export const prefillHref = (tab: 'slas' | 'checks', fqn: string) => `/reliability?tab=${tab}&add=${encodeURIComponent(fqn)}`;
export const tableHref = (fqn: string) => `/reliability/table/${encodeURIComponent(fqn)}`;

export function checkSparkValues(runs: { status: string; started_at: string }[]): number[] {
  return [...runs].sort((a, b) => a.started_at.localeCompare(b.started_at)).map((r) => (r.status === 'pass' ? 1 : 0));
}

/** Score breakdown rows: component score, weight and contribution. */
export function breakdown(h: { freshness_score: number; quality_score: number; reliability_score: number; details?: Record<string, unknown> }) {
  const w = (h.details?.weights ?? {}) as Record<string, number>;
  const rows = [
    { name: 'freshness', score: h.freshness_score, weight: w.freshness ?? 0 },
    { name: 'quality', score: h.quality_score, weight: w.quality ?? 0 },
    { name: 'reliability', score: h.reliability_score, weight: w.reliability ?? 0 },
  ];
  return rows.map((r) => ({ ...r, contribution: Math.round(r.score * r.weight * 100) / 100 }));
}

export type CheckRow = Check & Record<string, unknown>;

/** Table column for an incident: its fqn, else the job/MV it concerns (from detail or title). */
export function incidentTable(i: { fqn: string | null; title?: string | null; detail?: Record<string, unknown> | null }): string {
  if (i.fqn) return i.fqn;
  const outs = i.detail?.outputs;
  if (Array.isArray(outs) && typeof outs[0] === 'string') return outs[0];
  const m = /^job\s+(?:mv\.)?(\S+)/.exec(i.title ?? '');
  return m ? m[1] : (i.title ?? '');
}

/** Console's own query clients (console-<feature>/...) are not business consumers. */
export const isInternalConsumer = (name: string) => name.startsWith('console-') || name === 'console';
/** Physical versioned tables behind a managed MV (name__v2, ...). */
export const isPhysicalVersion = (fqn: string) => /__v\d+$/.test(fqn);

export function filterImpact<D extends { fqn: string }, C extends { name: string }>(downstream: D[], consumers: C[]) {
  return { downstream: downstream.filter((d) => !isPhysicalVersion(d.fqn)), consumers: consumers.filter((c) => !isInternalConsumer(c.name)) };
}

/** Case-insensitive substring scope over fqn (empty filter keeps everything). */
export const matchesScope = (fqn: string | null | undefined, q: string) => !q || (fqn ?? '').toLowerCase().includes(q.toLowerCase());
