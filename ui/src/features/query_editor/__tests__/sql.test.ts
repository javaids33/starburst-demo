import { describe, expect, it } from 'vitest';
import { errorPosition, parseTables, splitStatements, statementAt } from '../sql';

describe('splitStatements', () => {
  it('splits on semicolons', () => {
    expect(splitStatements('select 1; select 2;').map((s) => s.text)).toEqual(['select 1', 'select 2']);
  });
  it('ignores semicolons in quotes', () => {
    const s = splitStatements(`select 'a;b', "c;d" from t; select 'it''s;'`);
    expect(s.map((x) => x.text)).toEqual([`select 'a;b', "c;d" from t`, `select 'it''s;'`]);
  });
  it('ignores semicolons in comments', () => {
    const s = splitStatements('select 1 -- a; b\n; /* x; y */ select 2');
    expect(s).toHaveLength(2);
    expect(s[1].text).toBe('/* x; y */ select 2');
  });
  it('treats $$ bodies as opaque', () => {
    const s = splitStatements('create function f() as $$ a; b; $$; select 1');
    expect(s.map((x) => x.text)).toEqual(['create function f() as $$ a; b; $$', 'select 1']);
  });
  it('drops comment-only and empty segments', () => {
    expect(splitStatements('-- hi\n;;  ; select 1')).toHaveLength(1);
  });
  it('reports offsets', () => {
    const sql = 'select 1;\n  select 2';
    const [, b] = splitStatements(sql);
    expect(sql.slice(b.start, b.end)).toBe('select 2');
  });
});

describe('statementAt', () => {
  const sql = 'select 1;\nselect 2;\nselect 3';
  it('picks the statement under the cursor', () => {
    expect(statementAt(sql, 2)?.text).toBe('select 1');
    expect(statementAt(sql, 12)?.text).toBe('select 2');
    expect(statementAt(sql, sql.length)?.text).toBe('select 3');
  });
  it('cursor right after a semicolon belongs to the previous statement; after the newline to the next', () => {
    expect(statementAt(sql, 9)?.text).toBe('select 1');
    expect(statementAt(sql, 10)?.text).toBe('select 2');
  });
  it('second of two statements', () => {
    const two = 'select * from a;\nselect * from b';
    expect(statementAt(two, two.indexOf('from b'))?.text).toBe('select * from b');
  });
  it('null when empty', () => {
    expect(statementAt('  ', 1)).toBeNull();
  });
});

describe('errorPosition / parseTables', () => {
  it('maps statement-relative positions into the editor text', () => {
    const sql = 'select 1;\nselect * frm t';
    const st = splitStatements(sql)[1];
    expect(errorPosition(sql, st.start, 1, 10)).toEqual({ line: 2, column: 10 });
  });
  it('parses aliases', () => {
    const t = parseTables('select * from tpch.tiny.nation n join orders as o on 1=1 where x');
    expect(t).toEqual([
      { alias: 'n', parts: ['tpch', 'tiny', 'nation'] },
      { alias: 'o', parts: ['orders'] },
    ]);
  });
  it('does not treat keywords as aliases', () => {
    expect(parseTables('select * from t where a=1')[0].alias).toBe('t');
  });
});
