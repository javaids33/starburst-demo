import { describe, expect, it, vi } from 'vitest';
import { startRun } from '../run';

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200 });
}

describe('startRun', () => {
  it('uses the editor source and tags, pages via next_token', async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (u: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(u), init });
        if (String(u).includes('/results')) return json({ query_id: 'q1', state: 'FINISHED', rows: [[3]], next_token: null });
        return json({ query_id: 'q1', state: 'RUNNING', columns: [{ name: 'a', type: 'integer' }], rows: [[1], [2]], next_token: 'tok' });
      }),
    );
    const h = startRun('select a', { catalog: 'tpch', schema: 'tiny' }, () => {});
    const first = await h.done;
    expect(first.rows).toHaveLength(2);
    expect(first.nextToken).toBe('tok');
    const body = JSON.parse(String(calls[0].init?.body));
    expect(body).toMatchObject({ source: 'console-editor', client_tags: ['console', 'feature:query_editor'], catalog: 'tpch', max_rows: 1000 });
    await h.loadMore();
    expect(calls[1].url).toContain('/query/q1/results?token=tok');
  });

  it('cancel issues DELETE and marks cancelled', async () => {
    let release: (r: Response) => void = () => {};
    const calls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (u: RequestInfo | URL, init?: RequestInit) => {
        calls.push(`${init?.method} ${String(u)}`);
        if (init?.method === 'DELETE') return json(null);
        if (String(u).includes('/results')) return new Promise<Response>((r) => (release = r));
        return json({ query_id: 'q9', state: 'RUNNING', columns: [], rows: [], next_token: 't1' });
      }),
    );
    const snaps: string[] = [];
    const h = startRun('select count(*) from tpch.sf100.lineitem', {}, (s) => snaps.push(s.status));
    await new Promise((r) => setTimeout(r, 20));
    await h.cancel();
    release(json({ query_id: 'q9', state: 'FAILED', error: { message: 'canceled' } }));
    const final = await h.done;
    expect(calls).toContain('DELETE /api/v1/query/q9');
    expect(final.status).toBe('cancelled');
    expect(final.error).toBeNull();
  });

  it('surfaces SQL errors with positions', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ query_id: 'q2', state: 'FAILED', error: { message: 'bad', line: 1, column: 8 } })));
    const final = await startRun('selec', {}, () => {}).done;
    expect(final.status).toBe('error');
    expect(final.error?.column).toBe(8);
  });
});
