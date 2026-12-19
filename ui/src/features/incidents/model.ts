// Pure helpers for the incidents page: filters <-> API params, group filter targets.

export interface IncidentFilters extends Record<string, string> {
  status: string;
  kind: string;
  severity: string;
  team: string;
  fqn: string;
  q: string;
  show_noise: string; // '' (hidden, default) or '1'
  object_level: string; // table | schema | catalog
}

export const DEFAULT_FILTERS: IncidentFilters = {
  status: 'active',
  kind: '',
  severity: '',
  team: '',
  fqn: '',
  q: '',
  show_noise: '',
  object_level: 'table',
};

/** Query params for /incidents and /incidents/summary; empty filters are dropped. */
export function toParams(f: IncidentFilters): Record<string, string> {
  const p: Record<string, string> = {};
  for (const k of ['status', 'kind', 'severity', 'team', 'fqn', 'q'] as const) {
    if (f[k]) p[k] = f[k];
  }
  if (f.show_noise === '1') p.show_noise = 'true';
  return p;
}

export type GroupBy = 'kind' | 'object' | 'team';

/** Filter patch that drills into a bucket. Object buckets at schema/catalog level filter by prefix. */
export function drillPatch(by: GroupBy, key: string): Partial<IncidentFilters> {
  if (by === 'object') return { fqn: key === '(no object)' ? '' : key };
  return { [by]: key } as Partial<IncidentFilters>;
}

export function activeFilterCount(f: IncidentFilters): number {
  return (['kind', 'severity', 'team', 'fqn', 'q'] as const).filter((k) => f[k]).length + (f.status !== 'active' ? 1 : 0);
}

export function noiseLabel(hidden: number, shown: boolean): string {
  if (shown) return 'Showing test and synthetic incidents';
  return hidden > 0 ? `${hidden} test/synthetic hidden` : 'No test/synthetic incidents';
}
