import { describe, expect, it } from 'vitest';
import { EMPTY_DRAFT, draftErrors, pivotByType, totalsByApp, totalsByType } from '../model';

const rows = [
  { bucket: '2026-12-18T10:00:00+00:00', key: 'dashboard', queries: 3, cpu_s: 1, wall_s: 2 },
  { bucket: '2026-12-18T10:00:00+00:00', key: 'adhoc', queries: 2, cpu_s: 1, wall_s: 2 },
  { bucket: '2026-12-18T11:00:00+00:00', key: 'dashboard', queries: 1, cpu_s: 0.5, wall_s: 1 },
  { bucket: '2026-12-18T11:00:00+00:00', key: 'prod_app', queries: 4, cpu_s: 2, wall_s: 3 },
];

describe('pivotByType', () => {
  it('makes one row per bucket with a count per workload type', () => {
    const out = pivotByType(rows);
    expect(out).toHaveLength(2);
    expect(out[0]).toMatchObject({ label: '2026-12-18 10:00', dashboard: 3, adhoc: 2, workflow: 0, prod_app: 0 });
    expect(out[1]).toMatchObject({ dashboard: 1, prod_app: 4, adhoc: 0 });
  });

  it('is empty for no rows', () => {
    expect(pivotByType([])).toEqual([]);
  });
});

describe('totals', () => {
  it('sums queries per type including zero types', () => {
    expect(totalsByType(rows)).toEqual({ adhoc: 2, dashboard: 4, workflow: 0, prod_app: 4, unknown: 0 });
  });

  it('collapses app rows across buckets and sorts busiest first', () => {
    const apps = totalsByApp([
      { bucket: 'a', key: 'orders', queries: 1, cpu_s: 1, wall_s: 1 },
      { bucket: 'b', key: 'orders', queries: 2, cpu_s: 1, wall_s: 2 },
      { bucket: 'a', key: 'bi', queries: 5, cpu_s: 0, wall_s: 0 },
    ]);
    expect(apps.map((a) => [a.app, a.queries])).toEqual([
      ['bi', 5],
      ['orders', 3],
    ]);
    expect(apps[1]).toMatchObject({ cpu_s: 2, wall_s: 3 });
  });
});

describe('draftErrors', () => {
  it('accepts a complete draft', () => {
    expect(draftErrors({ ...EMPTY_DRAFT, name: 'n', pattern: 'x' })).toEqual([]);
  });

  it('flags missing fields and bad regex', () => {
    const errs = draftErrors({ ...EMPTY_DRAFT, name: ' ', pattern: '([x', match_op: 'regex' });
    expect(errs.some((e) => e.includes('Name'))).toBe(true);
    expect(errs.some((e) => e.startsWith('Invalid regex'))).toBe(true);
  });
});

import { filterSources, sourcesByType } from '../model';

describe('source filtering', () => {
  const src = [
    { source: 'acc-1', queries: 50, source_workload_type: 'unknown' },
    { source: 'superset', queries: 6, source_workload_type: 'dashboard' },
    { source: 'prod-app-pricing', queries: 6, source_workload_type: 'prod_app' },
  ];
  it('puts classified sources first', () => {
    expect(filterSources(src, '', '').map((r) => r.source)).toEqual(['prod-app-pricing', 'superset', 'acc-1']);
  });
  it('filters by type and text', () => {
    expect(filterSources(src, 'dashboard', '').map((r) => r.source)).toEqual(['superset']);
    expect(filterSources(src, '', 'PRICING').map((r) => r.source)).toEqual(['prod-app-pricing']);
  });
  it('summarises per type', () => {
    expect(sourcesByType(src).dashboard).toEqual({ sources: 1, queries: 6, names: ['superset'] });
  });
});
