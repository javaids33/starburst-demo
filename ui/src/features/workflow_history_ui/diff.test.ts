import { describe, it, expect } from 'vitest';
import { diffStats, extractSql, lineDiff, stableJson } from './diff';

describe('stableJson', () => {
  it('sorts keys so equal objects give equal text', () => {
    expect(stableJson({ b: 1, a: { d: 2, c: 3 } })).toBe(stableJson({ a: { c: 3, d: 2 }, b: 1 }));
  });
});

describe('lineDiff', () => {
  it('reports no changes for identical text', () => {
    const ops = lineDiff('a\nb', 'a\nb');
    expect(ops.every((o) => o.kind === 'same')).toBe(true);
    expect(diffStats(ops)).toEqual({ added: 0, removed: 0 });
  });
  it('marks removed and added lines', () => {
    const ops = lineDiff('a\nb\nc', 'a\nB\nc');
    expect(ops).toEqual([
      { kind: 'same', text: 'a' },
      { kind: 'del', text: 'b' },
      { kind: 'add', text: 'B' },
      { kind: 'same', text: 'c' },
    ]);
    expect(diffStats(ops)).toEqual({ added: 1, removed: 1 });
  });
  it('handles empty sides', () => {
    expect(diffStats(lineDiff('', 'x\ny'))).toEqual({ added: 2, removed: 0 });
    expect(diffStats(lineDiff('x', ''))).toEqual({ added: 0, removed: 1 });
  });
});

describe('extractSql', () => {
  it('reads sql, string statements and statement arrays', () => {
    expect(extractSql({ sql: 'select 1' })).toBe('select 1');
    expect(extractSql({ statements: 'select 2' })).toBe('select 2');
    expect(extractSql({ statements: ['select 3', 'select 4;'] })).toBe('select 3;\n\nselect 4;');
  });
  it('returns null when there is no SQL', () => {
    expect(extractSql({ nodes: [] })).toBeNull();
    expect(extractSql(null)).toBeNull();
  });
});
