import { describe, expect, it } from 'vitest';
import { charIndex, offsetToPos, splitStatements, toMarkers } from '../lib';

describe('splitStatements', () => {
  it('splits on semicolons and keeps blank chunks so indexes line up', () => {
    const parts = splitStatements('select 1;\n\nselect 2;');
    expect(parts.map((p) => p.text)).toEqual(['select 1', '\n\nselect 2', '']);
    expect(parts[1].start).toBe(9);
  });

  it('ignores semicolons inside quotes and comments', () => {
    const sql = "select 'a;b' as x, \"c;d\" -- not;here\n/* also;not */ from t;";
    expect(splitStatements(sql).map((p) => p.text)).toEqual([sql.slice(0, sql.length - 1), '']);
    expect(splitStatements("select 'it''s;ok'; select 2").length).toBe(2);
  });
});

describe('positions', () => {
  it('offsetToPos counts lines from 1', () => {
    expect(offsetToPos('ab\ncd', 4)).toEqual({ line: 2, column: 2 });
    expect(offsetToPos('ab', 0)).toEqual({ line: 1, column: 1 });
  });

  it('charIndex maps a 1-based (line, col) back into the text', () => {
    expect(charIndex('select *\nfrom t', 2, 6)).toBe(14);
    expect(charIndex('abc', 1, 99)).toBe(3);
  });
});

describe('toMarkers', () => {
  it('maps statement-relative positions into the full document, including a selection offset', () => {
    const fullSql = 'select 1;\nselect * from nope';
    const stmts = splitStatements(fullSql);
    const markers = toMarkers(
      [{ idx: 1, severity: 'error', message: 'bad table', line: 2, col: 15 }],
      stmts,
      fullSql,
      0,
    );
    expect(markers).toEqual([
      { startLineNumber: 2, startColumn: 15, endLineNumber: 2, endColumn: 19, message: 'bad table', severity: 'error' },
    ]);
  });

  it('uses the selection base offset and ignores unknown statement indexes', () => {
    const fullSql = 'x;\nselect nope';
    const selection = 'select nope';
    const base = fullSql.indexOf(selection);
    const stmts = splitStatements(selection);
    const markers = toMarkers(
      [
        { idx: 0, severity: 'warning', message: 'w', line: 1, col: 8 },
        { idx: 5, severity: 'error', message: 'ignored', line: 1, col: 1 },
      ],
      stmts,
      fullSql,
      base,
    );
    expect(markers).toHaveLength(1);
    expect(markers[0]).toMatchObject({ startLineNumber: 2, startColumn: 8, endColumn: 12, severity: 'warning' });
  });
});
