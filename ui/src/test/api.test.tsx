import { describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { api, ApiError, isNotInstalled, setAuthMode, setUnauthorizedHandler, useFeatureInstalled } from '../shell/api';
import { cancelQuery, openInEditor, runSql } from '../shell/trino';
import { registerSessionProvider, resetExtensions } from '../shell/extensions';
import { mockFetch } from './helpers';

describe('api', () => {
  it('404 throws ApiError(404)', async () => {
    mockFetch({});
    await expect(api.get('/nope')).rejects.toMatchObject({ name: 'ApiError', status: 404, message: 'not found' });
    try {
      await api.get('/nope');
    } catch (e) {
      expect(e).toBeInstanceOf(ApiError);
      expect(isNotInstalled(e)).toBe(true);
    }
  });

  it('sends base path, params, user header and JSON body', async () => {
    localStorage.setItem('console.user', 'alice');
    const f = mockFetch({ '/api/v1/x': { ok: true } });
    await api.post('/x', { a: 1 }, { q: 'z', skip: undefined });
    const [u, init] = f.mock.calls[0];
    expect(u).toBe('/api/v1/x?q=z');
    expect((init!.headers as Record<string, string>)['X-Console-User']).toBe('alice');
    expect(init!.body).toBe('{"a":1}');
  });

  it('401 in session mode calls the unauthorized handler', async () => {
    mockFetch({ '/api/v1/x': () => new Response('{}', { status: 401 }) });
    const h = vi.fn();
    setUnauthorizedHandler(h);
    setAuthMode('header');
    await expect(api.get('/x')).rejects.toBeInstanceOf(ApiError);
    expect(h).not.toHaveBeenCalled();
    setAuthMode('session');
    await expect(api.get('/x')).rejects.toBeInstanceOf(ApiError);
    expect(h).toHaveBeenCalledTimes(1);
    setAuthMode('header');
    setUnauthorizedHandler(null);
  });

  it('useFeatureInstalled is true only for status ok', async () => {
    mockFetch({ '/api/v1/features': [{ id: 'a', title: 'A', status: 'ok' }, { id: 'b', title: 'B', status: 'failed' }] });
    const qc = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const a = renderHook(() => useFeatureInstalled('a'), { wrapper });
    const b = renderHook(() => useFeatureInstalled('b'), { wrapper });
    await waitFor(() => expect(a.result.current).toBe(true));
    expect(b.result.current).toBe(false);
  });
});

describe('trino', () => {
  it('pages through results until maxRows and merges session providers', async () => {
    resetExtensions();
    registerSessionProvider('p', () => ({ a: '1', b: '1' }));
    localStorage.setItem('console.env', 'dev');
    const pages = [
      { query_id: 'q1', state: 'RUNNING', columns: [{ name: 'n', type: 'integer' }], rows: [[1], [2]], next_token: 't1', error: null },
      { query_id: 'q1', state: 'FINISHED', columns: [], rows: [[3], [4]], next_token: 't2', error: null },
    ];
    const f = mockFetch({
      '/api/v1/query/q1/results': () => pages[1],
      '/api/v1/query': () => pages[0],
    });
    const r = await runSql('select n', { maxRows: 3, session: { b: '2' }, source: 'console-x', clientTags: ['t'] });
    expect(r.rows).toEqual([[1], [2], [3]]);
    expect(r.columns).toEqual([{ name: 'n', type: 'integer' }]);
    expect(r.queryId).toBe('q1');
    const body = JSON.parse(f.mock.calls[0][1]!.body as string);
    expect(body).toMatchObject({ sql: 'select n', max_rows: 3, env: 'dev', session: { a: '1', b: '2' }, source: 'console-x', client_tags: ['t'] });
    expect(String(f.mock.calls[1][0])).toContain('token=t1');
    resetExtensions();
  });

  it('returns the error and cancel issues DELETE', async () => {
    const f = mockFetch({ '/api/v1/query': { query_id: 'q', state: 'FAILED', error: { message: 'bad', line: 1, column: 2 } } });
    const r = await runSql('x');
    expect(r.error?.message).toBe('bad');
    expect(r.state).toBe('FAILED');
    await cancelQuery('abc');
    expect(f.mock.calls.at(-1)![1]!.method).toBe('DELETE');
  });

  it('openInEditor builds the editor url', () => {
    const nav = vi.fn();
    openInEditor(nav, 'select 1', { catalog: 'c', schema: 's' });
    const u = new URL(nav.mock.calls[0][0], 'http://x');
    expect(u.pathname).toBe('/query');
    expect(u.searchParams.get('sql')).toBe('select 1');
    expect(u.searchParams.get('catalog')).toBe('c');
  });
});
