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
