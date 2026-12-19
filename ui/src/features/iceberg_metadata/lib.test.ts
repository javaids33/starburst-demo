import { describe, expect, it } from 'vitest';
import { SMALL_FILE_BYTES, addedRecordsSeries, columnKind, isSmallFileMedian, median, queryAsOfSql, sizeHistogram, tablePath, toObjects } from './lib';
import { diffLines } from './SnapshotsView';

const MB = 1024 * 1024;

describe('iceberg_metadata lib', () => {
  it('builds encoded API paths', () => {
    expect(tablePath({ catalog: 'iceberg', schema: 'demo', table: 't' }, 'files')).toBe('/iceberg_metadata/iceberg/demo/t/files');
    expect(tablePath({ catalog: 'c', schema: 'a b', table: 'x/y' }, 'summary')).toBe('/iceberg_metadata/c/a%20b/x%2Fy/summary');
  });

  it('turns columns and rows into objects', () => {
    const objs = toObjects({ columns: [{ name: 'a', type: 'bigint' }, { name: 'b', type: 'varchar' }], rows: [[1, 'x']] });
    expect(objs).toEqual([{ a: 1, b: 'x' }]);
    expect(toObjects(undefined)).toEqual([]);
  });

  it('classifies Trino types for display', () => {
    expect(columnKind('timestamp(6) with time zone')).toBe('time');
    expect(columnKind('bigint')).toBe('number');
    expect(columnKind('varchar')).toBe('text');
    expect(columnKind('map(varchar, varchar)')).toBe('text');
  });

  it('computes medians', () => {
    expect(median([])).toBeNull();
    expect(median([3, 1, 2])).toBe(2);
    expect(median([1, 2, 3, 4])).toBe(2.5);
  });

  it('flags a small-file median below 32 MB', () => {
    expect(isSmallFileMedian([1 * MB, 2 * MB, 40 * MB])).toBe(true);
    expect(isSmallFileMedian([100 * MB, 200 * MB])).toBe(false);
    expect(isSmallFileMedian([])).toBe(false);
    expect(SMALL_FILE_BYTES).toBe(32 * MB);
  });

  it('buckets file sizes', () => {
    const h = sizeHistogram([0.5 * MB, 5 * MB, 20 * MB, 64 * MB, 300 * MB, 2000 * MB]);
    expect(h.map((b) => b.files)).toEqual([1, 1, 1, 1, 1, 1]);
    expect(h[0].bucket).toBe('<1 MB');
    expect(sizeHistogram([]).every((b) => b.files === 0)).toBe(true);
  });

  it('orders added-records oldest first', () => {
    const series = addedRecordsSeries([
      { snapshot_id: 2, committed_at: '2026-01-02 10:00:00.000 UTC', summary: { 'added-records': '5' } },
      { snapshot_id: 1, committed_at: '2026-01-01 10:00:00.000 UTC', summary: { 'added-records': 'x' } },
    ]);
    expect(series).toEqual([
      { snapshot: '2026-01-01 10:00:00', added: 0 },
      { snapshot: '2026-01-02 10:00:00', added: 5 },
    ]);
  });

  it('builds the as-of query for the SQL editor', () => {
    expect(queryAsOfSql({ catalog: 'iceberg', schema: 'demo', table: 't' }, 42)).toBe(
      'SELECT * FROM iceberg.demo.t FOR VERSION AS OF 42 LIMIT 100',
    );
  });

  it('lists diff lines for added, removed and changed keys', () => {
    const lines = diffLines({
      snapshot_id: 2,
      against: 1,
      from: {},
      to: {},
      added: { operation: 'append' },
      removed: { engine: 'trino' },
      changed: { 'total-records': { from: '25', to: '50' } },
    });
    expect(lines.map((l) => l.change)).toEqual(['added', 'removed', 'changed']);
    expect(lines[2]).toEqual({ key: 'total-records', change: 'changed', from: '25', to: '50' });
  });
});
