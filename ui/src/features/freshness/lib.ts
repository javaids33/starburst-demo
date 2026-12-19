export interface FreshnessItem {
  fqn: string;
  catalog: string;
  schema: string;
  table: string;
  kind: 'table' | 'view' | 'mv';
  last_data_change_at: string | null;
  age_minutes: number | null;
  last_writer: string | null;
  last_query_id: string | null;
  source: string | null;
  last_snapshot_id: number | null;
  last_checked_at: string | null;
  dropped: boolean;
  internal?: boolean;
  owner?: string | null;
  team?: string | null;
}

export interface SlaStatus {
  fqn: string;
  state: string;
  due_at: string | null;
  owner: string | null;
}

/** Catalog explorer page of a table. */
export function tableHref(t: { catalog: string; schema: string; table: string }): string {
  return ['/catalogs', t.catalog, t.schema, t.table].map((p, i) => (i === 0 ? p : '/' + encodeURIComponent(p))).join('');
}

export type FreshTone = 'success' | 'warn' | 'danger' | 'muted';

/** green < 24h, amber < 72h, else red; unknown age is muted. */
export function ageTone(ageMinutes: number | null | undefined): FreshTone {
  if (ageMinutes == null || Number.isNaN(ageMinutes)) return 'muted';
  if (ageMinutes < 24 * 60) return 'success';
  if (ageMinutes < 72 * 60) return 'warn';
  return 'danger';
}

/** freshness_sla state -> tone. */
export function slaTone(state: string | null | undefined): FreshTone | null {
  switch ((state ?? '').toLowerCase()) {
    case 'ok':
      return 'success';
    case 'at_risk':
      return 'warn';
    case 'breached':
      return 'danger';
    default:
      return null; // unknown / no SLA: fall back to age
  }
}

export function ageMinutesOf(iso: string | null | undefined, now = Date.now()): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : Math.max(0, (now - t) / 60000);
}

export const PAGE_SIZE = 200;

/** Stale filter: '' and unset default to > 24h; 'all' disables it. */
export function staleParam(v: string): string | undefined {
  if (v === 'all') return undefined;
  return v || '1440';
}
