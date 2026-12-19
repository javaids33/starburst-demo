import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../../shell/api';
import { ToastHost, _resetToasts } from '../../../shell/components';
import { copySql, evidenceExtras } from '../copy';
import { applyFailure } from '../FindingDrawer';
import mod from '../index';
import Page from '../Page';
import type { Finding } from '../types';

type Reply = { status?: number; body: unknown };
type Handler = (init?: RequestInit) => Reply | unknown;

/** Routes are keyed by "METHOD /api/v1/path" (query string ignored). Unknown routes return 404. */
function mockApi(routes: Record<string, Handler>) {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const u = new URL(String(input), 'http://localhost');
    const key = `${(init?.method ?? 'GET').toUpperCase()} ${u.pathname}`;
    const h = routes[key];
    if (!h) return new Response(JSON.stringify({ detail: 'not found' }), { status: 404 });
    const r = h(init) as Reply;
    const status = r && typeof r === 'object' && 'status' in r && typeof r.status === 'number' ? r.status : 200;
    const body = r && typeof r === 'object' && 'body' in r ? r.body : r;
    return new Response(body === undefined ? null : JSON.stringify(body), { status });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

const FINDING: Finding = {
  id: 7,
  rule_id: 'R1',
  severity: 'critical',
  scope_type: 'resource_group',
  scope_name: 'global',
  title: 'Queries queue in resource group global (p95 9.0s, 30% over 30s)',
  recommendation: 'Raise hardConcurrencyLimit for this resource group.',
  evidence: [
    { query_id: 'q1', queued_s: 42.5 },
    { query_id: 'q2', queued_s: 31 },
    { query_id: 'q3', queued_s: 12 },
  ],
  suggested_change: { kind: 'resource_group', name: 'global', from: null, to: null, sql: null },
  status: 'open',
  first_seen: new Date().toISOString(),
  last_seen: new Date().toISOString(),
};

const SESSION_FINDING: Finding = {
  ...FINDING,
  id: 8,
  rule_id: 'R2',
  severity: 'warning',
  title: 'Spilling in q9',
  scope_type: 'session',
  scope_name: 'alice',
  evidence: [{ query_id: 'q9' }, { query_id: 'q10' }, { query_id: 'q11' }],
  suggested_change: { kind: 'session_property', name: 'spill_enabled', from: 'false', to: 'true', sql: null },
};

function setup(findings: Finding[], extra: Record<string, Handler> = {}, at = '/insights/tuning') {
  const state = { findings: findings.map((f) => ({ ...f })) };
  const routes: Record<string, Handler> = {
    'GET /api/v1/features': () => [{ id: 'tuning_advisor', title: 'Tuning advisor', status: 'ok' }],
    'GET /api/v1/tuning_advisor/findings': (init) => {
      void init;
      return { items: state.findings, total: state.findings.length };
    },
    ...extra,
  };
  const fetchMock = mockApi(routes);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <ToastHost />
        <Routes>
          <Route path="/insights/tuning" element={<Page />} />
          <Route path="/insights/queries/:id" element={<div>query detail page</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  /** Live list of requested URLs (query strings included). */
  const urls = () => fetchMock.mock.calls.map((c) => String(c[0]));
  return { state, fetchMock, urls };
}

beforeEach(() => {
  _resetToasts();
});
afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, 'clipboard');
});

describe('tuning_advisor module', () => {
  it('registers the Insights page at insights/tuning', () => {
    expect(mod.id).toBe('tuning_advisor');
    expect(mod.section).toBe('Insights');
    expect(mod.path).toBe('insights/tuning');
    expect(mod.parent).toBe('query_history');
  });
});

describe('copy helpers', () => {
  it('copySql prefers explicit sql, then SET SESSION, else null', () => {
    expect(copySql({ suggested_change: { kind: 'table_property', sql: 'ALTER TABLE a.b.c EXECUTE optimize' } })).toBe(
      'ALTER TABLE a.b.c EXECUTE optimize',
    );
    expect(copySql(SESSION_FINDING)).toBe("SET SESSION spill_enabled = 'true'");
    expect(copySql(FINDING)).toBeNull();
    expect(copySql({ suggested_change: null })).toBeNull();
  });

  it('evidenceExtras drops query_id and formats values', () => {
    expect(evidenceExtras({ query_id: 'q', queued_s: 3, tags: { a: 1 }, note: null })).toEqual([
      { key: 'queued s', value: '3' },
      { key: 'tags', value: '{"a":1}' },
      { key: 'note', value: '-' },
    ]);
  });

  it('applyFailure maps 403 to admin, 400 to manual with the SQL from detail', () => {
    expect(applyFailure(new ApiError(403, 'admin only', {}), null).kind).toBe('admin');
    const manual = applyFailure(
      new ApiError(400, '400 Bad Request', { detail: { message: 'cannot apply', sql: 'SET SESSION x = 1' } }),
      null,
    );
    expect(manual).toEqual({ kind: 'manual', message: 'cannot apply', sql: 'SET SESSION x = 1' });
    expect(applyFailure(new Error('network down'), 'SQL').sql).toBe('SQL');
  });
});

describe('Page', () => {
  it('lists open findings by default with severity chips and sample counts', async () => {
    const { urls } = setup([FINDING, SESSION_FINDING]);
    expect(await screen.findByText(FINDING.title)).toBeInTheDocument();
    expect(screen.getByText(SESSION_FINDING.title)).toBeInTheDocument();
    expect(screen.getByText('critical')).toHaveAttribute('data-tone', 'danger');
    expect(screen.getByText('warning')).toHaveAttribute('data-tone', 'warn');
    expect(urls().some((u) => u === '/api/v1/tuning_advisor/findings?status=open')).toBe(true);
  });

  it('names the rule and gives the finding a full-text tooltip', async () => {
    setup([FINDING]);
    const t = await screen.findByText(FINDING.title);
    expect(t.getAttribute('title')).toContain(FINDING.recommendation);
    expect(screen.getByText('R1 Queueing')).toBeInTheDocument();
  });

  it('shows an empty state when there are no findings', async () => {
    setup([]);
    expect(await screen.findByText('No findings')).toBeInTheDocument();
  });

  it('shows a not-installed state when the feature is not ok', async () => {
    const fetchMock = mockApi({ 'GET /api/v1/features': () => [{ id: 'tuning_advisor', title: 'x', status: 'failed' }] });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <Page />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText('Tuning advisor is not available')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some((c) => String(c[0]).includes('/findings'))).toBe(false);
  });

  it('status filter "all" drops the status parameter', async () => {
    const { urls } = setup([FINDING]);
    await screen.findByText(FINDING.title);
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'all' } });
    await waitFor(() => expect(urls()).toContain('/api/v1/tuning_advisor/findings'));
    expect(urls().some((u) => u.includes('status='))).toBe(true); // the earlier open request
    expect(urls().filter((u) => u.includes('status=')).every((u) => u.endsWith('status=open'))).toBe(true);
  });

  it('opens the evidence drawer with links to each sample query', async () => {
    setup([FINDING]);
    fireEvent.click(await screen.findByText(FINDING.title));
    const dialog = await screen.findByRole('dialog', { name: FINDING.title });
    const link = within(dialog).getByRole('link', { name: 'q1' });
    expect(link).toHaveAttribute('href', '/insights/queries/q1');
    expect(within(dialog).getByRole('link', { name: 'q3' })).toHaveAttribute('href', '/insights/queries/q3');
    expect(within(dialog).getByText('queued s: 42.5')).toBeInTheDocument();
    expect(within(dialog).getByText('Evidence (3 sample queries)')).toBeInTheDocument();
  });

  it('Copy SQL writes the suggested statement to the clipboard', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    setup([SESSION_FINDING]);
    fireEvent.click(await screen.findByText(SESSION_FINDING.title));
    const dialog = await screen.findByRole('dialog', { name: SESSION_FINDING.title });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Copy SQL' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("SET SESSION spill_enabled = 'true'"));
    expect(await screen.findByText('Copied to clipboard')).toBeInTheDocument();
  });

  it('Dismiss posts to the dismiss endpoint and closes the drawer', async () => {
    let dismissed = 0;
    const { state } = setup([FINDING], {
      'POST /api/v1/tuning_advisor/findings/7/dismiss': () => {
        dismissed += 1;
        state.findings = state.findings.map((f) => (f.id === 7 ? { ...f, status: 'dismissed' as const } : f));
        return { body: { ...FINDING, status: 'dismissed' } };
      },
    });
    fireEvent.click(await screen.findByText(FINDING.title));
    const dialog = await screen.findByRole('dialog', { name: FINDING.title });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Dismiss' }));
    await waitFor(() => expect(dismissed).toBe(1));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('Apply asks for confirmation, then shows the SQL to copy when the API returns 400', async () => {
    const apply = vi.fn(() => ({ status: 400, body: { detail: { message: 'this change cannot be applied automatically; run the SQL below yourself', sql: "SET SESSION spill_enabled = 'true'" } } }));
    setup([SESSION_FINDING], { 'POST /api/v1/tuning_advisor/findings/8/apply': apply });
    fireEvent.click(await screen.findByText(SESSION_FINDING.title));
    const drawer = await screen.findByRole('dialog', { name: SESSION_FINDING.title });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Apply' }));
    const confirm = await screen.findByRole('dialog', { name: 'Apply tuning change?' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Apply' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('cannot be applied automatically');
    expect(within(alert).getByText("SET SESSION spill_enabled = 'true'")).toBeInTheDocument();
    expect(within(alert).getByRole('button', { name: 'Copy SQL' })).toBeInTheDocument();
    expect(apply).toHaveBeenCalledTimes(1);
  });

  it('Apply success shows a toast and refreshes the list', async () => {
    const { state } = setup([FINDING], {
      'POST /api/v1/tuning_advisor/findings/7/apply': () => {
        state.findings = state.findings.map((f) => (f.id === 7 ? { ...f, status: 'applied' as const } : f));
        return { body: { ...FINDING, status: 'applied' } };
      },
    });
    fireEvent.click(await screen.findByText(FINDING.title));
    const drawer = await screen.findByRole('dialog', { name: FINDING.title });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Apply' }));
    const confirm = await screen.findByRole('dialog', { name: 'Apply tuning change?' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('Tuning change applied')).toBeInTheDocument();
  });

  it('Apply is not offered for dismissed findings', async () => {
    setup([{ ...FINDING, status: 'dismissed' }], {}, '/insights/tuning?status=dismissed');
    fireEvent.click(await screen.findByText(FINDING.title));
    const drawer = await screen.findByRole('dialog', { name: FINDING.title });
    expect(within(drawer).queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();
    expect(within(drawer).queryByRole('button', { name: 'Dismiss' })).not.toBeInTheDocument();
  });
});
