import { describe, expect, it, vi } from 'vitest';
import { buildEditorCtx } from '../actions';
import { getEditorActions, registerEditorAction, resetExtensions, type Marker } from '../../../shell/extensions';

describe('editor action ctx', () => {
  it('passes sql, selection, catalog, schema and working callbacks', async () => {
    resetExtensions();
    const setMarkers = vi.fn();
    const openPanel = vi.fn();
    const insertText = vi.fn();
    const marker: Marker = { startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 4, message: 'bad', severity: 'error' };
    let seen: unknown = null;
    registerEditorAction({
      id: 'test',
      label: 'Test',
      run(ctx) {
        seen = ctx;
        ctx.setMarkers([marker]);
        ctx.openPanel('P', 'node');
        ctx.insertText('x');
      },
    });
    const ctx = buildEditorCtx({
      getText: () => 'select 1',
      getSelection: () => 'select',
      catalog: 'tpch',
      schema: 'tiny',
      setMarkers,
      openPanel,
      insertText,
    });
    await getEditorActions()[0].run(ctx);
    expect(seen).toMatchObject({ sql: 'select 1', selection: 'select', catalog: 'tpch', schema: 'tiny' });
    expect(setMarkers).toHaveBeenCalledWith([marker]);
    expect(openPanel).toHaveBeenCalledWith('P', 'node');
    expect(insertText).toHaveBeenCalledWith('x');
    resetExtensions();
  });
});

import { resolveCatalogSchema } from '../actions';
import { isVersionedTable, rankSuggestions, type Suggestion } from '../completion';

describe('catalog/schema defaults from FROM clause', () => {
  it('uses the qualified table when the session has none', () => {
    expect(resolveCatalogSchema('select * from iceberg.acme.exec_kpi')).toEqual({ catalog: 'iceberg', schema: 'acme' });
    expect(resolveCatalogSchema('select 1', 'a', 'b')).toEqual({ catalog: 'a', schema: 'b' });
  });
});

describe('rankSuggestions', () => {
  const s = (label: string, kind: Suggestion['kind'], score?: number): Suggestion => ({ label, insertText: label, kind, score });
  it('puts columns before functions in a select list', () => {
    const sql = 'SELECT  FROM t';
    const r = rankSuggestions([s('abs', 'function'), s('SELECT', 'keyword'), s('zeta', 'column')], sql, 7);
    expect(r.map((x) => x.label)).toEqual(['zeta', 'SELECT', 'abs']);
  });
  it('demotes __vN tables and ranks by score', () => {
    const sql = 'SELECT * FROM iceberg.acme.';
    const r = rankSuggestions([s('a__v4', 'table', 9), s('b', 'table', 1), s('c', 'table', 5)], sql, sql.length);
    expect(r.map((x) => x.label)).toEqual(['c', 'b', 'a__v4']);
    expect(isVersionedTable('x__v12')).toBe(true);
  });
});
