import {
  buildSaveAsMvBody,
  durationSeries,
  emptySaveAsMvForm,
  failureSummary,
  freshnessOf,
  mvFqn,
  normalizeRefresh,
  validateCron,
  validateSaveAsMv,
} from '../lib';

describe('managed_mv lib', () => {
  it('builds the canonical fqn (lowercase, dot-joined)', () => {
    expect(mvFqn({ catalog: 'Iceberg', schema_name: 'Sales', name: 'Orders_MV' })).toBe('iceberg.sales.orders_mv');
  });

  it('normalizes refresh rows from either id shape and derives duration', () => {
    const r = normalizeRefresh({
      refresh_id: 'r1',
      mv_id: 7,
      state: 'FINISHED',
      started_at: '2026-01-01T00:00:00Z',
      finished_at: '2026-01-01T00:01:30Z',
      target_fqn: 'iceberg.sales.orders_mv',
      rows_written: 42,
    });
    expect(r.id).toBe('r1');
    expect(r.duration_s).toBe(90);
    expect(r.physical_table).toBe('iceberg.sales.orders_mv');
    expect(r.rows_written).toBe(42);
  });

  it('keeps an explicit duration_s and returns null when unfinished', () => {
    expect(normalizeRefresh({ id: 'a', duration_s: 5, started_at: null, finished_at: null }).duration_s).toBe(5);
    expect(normalizeRefresh({ id: 'b', started_at: '2026-01-01T00:00:00Z', finished_at: null }).duration_s).toBeNull();
  });

  it('builds the duration series oldest first, finished only, capped', () => {
    const rows = [
      normalizeRefresh({ id: 'c', started_at: '2026-01-03T00:00:00Z', finished_at: '2026-01-03T00:00:10Z' }),
      normalizeRefresh({ id: 'a', started_at: '2026-01-01T00:00:00Z', finished_at: '2026-01-01T00:00:05Z' }),
      normalizeRefresh({ id: 'b', started_at: '2026-01-02T00:00:00Z', finished_at: null }),
    ];
    expect(durationSeries(rows)).toEqual([5, 10]);
    expect(durationSeries(rows, 1)).toEqual([10]);
  });

  it('maps staleness to FRESH / STALE / UNKNOWN', () => {
    expect(freshnessOf(undefined)).toBe('UNKNOWN');
    expect(freshnessOf({ stale: true, sources: [] })).toBe('STALE');
    expect(freshnessOf({ stale: false, sources: [] })).toBe('FRESH');
  });

  it('validates the Save-as-MV form', () => {
    const ok = { ...emptySaveAsMvForm('iceberg', 'sales'), name: 'orders_mv' };
    expect(validateSaveAsMv(ok, 'select 1')).toBeNull();
    expect(validateSaveAsMv(ok, '   ')).toMatch(/empty/);
    expect(validateSaveAsMv({ ...ok, name: '' }, 'select 1')).toMatch(/Name is required/);
    expect(validateSaveAsMv({ ...ok, name: 'bad name' }, 'select 1')).toMatch(/letters/);
    expect(validateSaveAsMv({ ...ok, catalog: '' }, 'select 1')).toMatch(/Catalog/);
    expect(validateSaveAsMv({ ...ok, mode: 'append_incremental' }, 'select 1')).toMatch(/Incremental key/);
    expect(validateSaveAsMv({ ...ok, keepVersions: '0' }, 'select 1')).toMatch(/Keep versions/);
  });

  it('builds the create body and omits blank optional fields', () => {
    const body = buildSaveAsMvBody({ ...emptySaveAsMvForm('Iceberg', 'Sales'), name: 'Orders_MV', owner: ' me ', team: ' ' }, 'select 1');
    expect(body).toEqual({
      catalog: 'iceberg',
      schema_name: 'sales',
      name: 'orders_mv',
      definition_sql: 'select 1',
      refresh_mode: 'replace',
      keep_versions: 2,
      owner: 'me',
    });
    const inc = buildSaveAsMvBody(
      { ...emptySaveAsMvForm('c', 's'), name: 'n', mode: 'append_incremental', incrementalKey: 'Order_Date' },
      'select 1',
    );
    expect(inc).toMatchObject({ refresh_mode: 'append_incremental', incremental_key: 'order_date' });
  });

  it('checks the cron field count', () => {
    expect(validateCron('0 * * * *')).toBeNull();
    expect(validateCron('* * *')).toMatch(/5 fields/);
  });

  it('summarises a failed refresh and keeps snapshot ids as strings', () => {
    const st = { stale: true, sources: [], last_failure: { at: null, error: 'Column x missing' } };
    expect(failureSummary(st, 5)).toBe('Last refresh failed: Column x missing. Still serving v5 (last good).');
    expect(failureSummary({ stale: false, sources: [] }, 5)).toBeNull();
    expect(freshnessOf(st)).toBe('STALE');
  });
});
