import { describe, expect, it } from 'vitest';
import { isPassthrough, previewSql, tableLabel, newId, PREVIEW_ROWS } from '../sql';

describe('previewSql', () => {
  it('wraps SELECT in a 100-row LIMIT subquery', () => {
    expect(previewSql('SELECT 1 AS x')).toBe('SELECT * FROM (\nSELECT 1 AS x\n) LIMIT 100');
    expect(PREVIEW_ROWS).toBe(100);
  });

  it('wraps WITH statements', () => {
    expect(previewSql('WITH a AS (SELECT 1 x) SELECT x FROM a')).toContain('WITH a AS (SELECT 1 x) SELECT x FROM a\n) LIMIT 100');
  });

  it('strips trailing semicolons before wrapping', () => {
    expect(previewSql('  SELECT 1;  ;')).toBe('SELECT * FROM (\nSELECT 1\n) LIMIT 100');
  });

  it('keeps a trailing line comment from swallowing the closing parenthesis', () => {
    const out = previewSql('SELECT 1 -- note');
    expect(out.split('\n')[1]).toBe('SELECT 1 -- note');
    expect(out.endsWith('\n) LIMIT 100')).toBe(true);
  });

  it('runs SHOW, DESCRIBE and EXPLAIN as written', () => {
    expect(previewSql('show schemas from tpch')).toBe('show schemas from tpch');
    expect(previewSql('DESCRIBE tpch.tiny.nation')).toBe('DESCRIBE tpch.tiny.nation');
    expect(isPassthrough('EXPLAIN SELECT 1')).toBe(true);
    expect(isPassthrough('SELECT 1')).toBe(false);
  });
});

describe('tableLabel', () => {
  it('renders strings, fqn objects and catalog/schema/table objects', () => {
    expect(tableLabel('iceberg.s.t')).toBe('iceberg.s.t');
    expect(tableLabel({ fqn: 'a.b.c' })).toBe('a.b.c');
    expect(tableLabel({ catalog: 'a', schema: 'b', table: 'c' })).toBe('a.b.c');
    expect(tableLabel(42)).toBe('42');
  });
});

describe('newId', () => {
  it('returns distinct ids', () => {
    expect(newId()).not.toBe(newId());
  });
});
