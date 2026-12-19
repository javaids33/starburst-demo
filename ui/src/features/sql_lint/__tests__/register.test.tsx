import { beforeEach, describe, expect, it, vi } from 'vitest';
import { getEditorActions, type EditorCtx } from '../../../shell/extensions';

const post = vi.fn();
vi.mock('../../../shell/api', () => ({ api: { post: (...args: unknown[]) => post(...args) } }));

import { VALIDATE_ACTION_ID } from '../register';

describe('registration', () => {
  it('registers Validate at import time', () => {
    expect(getEditorActions().find((a) => a.id === VALIDATE_ACTION_ID)?.label).toBe('Validate');
  });
});

function fakeCtx(over: Partial<EditorCtx> = {}): EditorCtx & { setMarkers: ReturnType<typeof vi.fn>; openPanel: ReturnType<typeof vi.fn> } {
  return {
    sql: 'select * from tpch.tiny.nope',
    selection: '',
    catalog: 'tpch',
    schema: 'tiny',
    setMarkers: vi.fn(),
    openPanel: vi.fn(),
    insertText: vi.fn(),
    ...over,
  } as never;
}

describe('Validate editor action', () => {
  beforeEach(() => {
    post.mockReset();
  });

  it('posts the statements and sets markers plus a Reads/Writes panel', async () => {
    post.mockResolvedValue({
      diagnostics: [{ idx: 0, severity: 'error', message: "Table 'tpch.tiny.nope' does not exist", line: 1, col: 15 }],
      io: [{ idx: 0, reads: [], writes: null }],
    });
    const { validateInEditor } = await import('../register');
    const ctx = fakeCtx();
    await validateInEditor(ctx);
    expect(post).toHaveBeenCalledWith('/sql_lint/check', {
      statements: ['select * from tpch.tiny.nope'],
      catalog: 'tpch',
      schema: 'tiny',
    });
    expect(ctx.setMarkers).toHaveBeenCalledWith([
      expect.objectContaining({ startLineNumber: 1, startColumn: 15, severity: 'error' }),
    ]);
    expect(ctx.openPanel).toHaveBeenCalledWith('Reads/Writes', expect.anything());
  });

  it('checks only the selection and offsets markers into the whole document', async () => {
    post.mockResolvedValue({
      diagnostics: [{ idx: 0, severity: 'error', message: 'x', line: 1, col: 1 }],
      io: [{ idx: 0, reads: [], writes: null }],
    });
    const { validateInEditor } = await import('../register');
    const ctx = fakeCtx({ sql: 'select 1;\nselect nope', selection: 'select nope' });
    await validateInEditor(ctx);
    expect(post.mock.calls[0][1]).toMatchObject({ statements: ['select nope'] });
    expect(ctx.setMarkers).toHaveBeenCalledWith([expect.objectContaining({ startLineNumber: 2, startColumn: 1 })]);
  });
});
