import { describe, expect, it } from 'vitest';
import { chartRows, killErrorMessage, parseTrinoTs, sqlPreview, trinoUiHref, type Sample } from '../model';

const sample = (over: Partial<Sample> = {}): Sample => ({
  ts: '2026-12-18T12:00:00.000Z',
  up: true,
  active_nodes: 1,
  running: 3,
  queued: 2,
  blocked: 0,
  failed_1m: 0,
  finished_1m: 10,
  heap_used_bytes: 100,
  heap_max_bytes: 400,
  cpu_load: 0.1,
  ...over,
});

describe('parseTrinoTs', () => {
  it('parses Trino UTC timestamps with fractions', () => {
    expect(parseTrinoTs('2026-12-19 01:28:45.220 UTC')).toBe(Date.parse('2026-12-19T01:28:45.220Z'));
  });
  it('parses short fractions and ISO strings', () => {
    expect(parseTrinoTs('2026-12-19 01:28:45.2 UTC')).toBe(Date.parse('2026-12-19T01:28:45.200Z'));
    expect(parseTrinoTs('2026-12-19T01:28:45Z')).toBe(Date.parse('2026-12-19T01:28:45Z'));
  });
  it('returns null for empty or unparseable input', () => {
    expect(parseTrinoTs(null)).toBeNull();
    expect(parseTrinoTs('')).toBeNull();
    expect(parseTrinoTs('not a time')).toBeNull();
  });
});

describe('chartRows', () => {
  it('keeps values for up samples and nulls for down samples', () => {
    const rows = chartRows([sample(), sample({ ts: '2026-12-18T12:00:15.000Z', up: false })], 'en-US');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toMatchObject({ running: 3, queued: 2, heap_used: 100, heap_max: 400 });
    expect(rows[1]).toMatchObject({ running: null, queued: null, heap_used: null, heap_max: null });
    expect(typeof rows[0].t).toBe('string');
  });
  it('uses the raw timestamp when it cannot be parsed', () => {
    expect(chartRows([sample({ ts: 'bogus' })])[0].t).toBe('bogus');
  });
});

describe('sqlPreview', () => {
  it('collapses whitespace and truncates', () => {
    expect(sqlPreview('SELECT\n  1\n  FROM   t')).toBe('SELECT 1 FROM t');
    const long = 'x'.repeat(200);
    const out = sqlPreview(long, 20);
    expect(out.length).toBe(20);
    expect(out.endsWith('\u2026')).toBe(true);
  });
  it('handles null', () => {
    expect(sqlPreview(null)).toBe('');
  });
});

describe('trinoUiHref and kill messages', () => {
  it('builds the Trino UI link without a trailing slash', () => {
    expect(trinoUiHref('http://localhost:8080/')).toBe('http://localhost:8080/ui');
    expect(trinoUiHref('')).toBeNull();
  });
  it('explains kill failures', () => {
    expect(killErrorMessage(403, 'admin only')).toMatch(/admins/);
    expect(killErrorMessage(404, 'query not found')).toMatch(/finished/);
    expect(killErrorMessage(502, '')).toBe('Kill failed.');
  });
});
