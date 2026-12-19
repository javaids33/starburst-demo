import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WorkflowHistory, toIsoOrUndefined } from './History';
import Page from './Page';
import mod from './index';
import { getFeaturePanels, resetExtensions } from '../../shell/extensions';

type Call = { method: string; url: string; body: unknown };
const calls: Call[] = [];
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });

const versions = [
  { workflow_id: 'nightly', workflow_type: 'dag', version: 1, name: 'nightly', definition: { nodes: [{ key: 'A' }], edges: [] }, author: 'ana', created_at: '2026-12-01T00:00:00Z', content_hash: 'aaaaaaaaaaaaaaaa', cluster_id: 'dev' },
  { workflow_id: 'nightly', workflow_type: 'dag', version: 2, name: 'nightly', definition: { nodes: [{ key: 'A' }, { key: 'B' }], edges: [{ from: 'A', to: 'B' }] }, author: 'ana', created_at: '2026-12-02T00:00:00Z', content_hash: 'bbbbbbbbbbbbbbbb', cluster_id: 'dev' },
];
let restoreStatus = 200;

function mockFetch() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = new URL(input, 'http://localhost');
      const method = init?.method ?? 'GET';
      calls.push({ method, url: url.pathname + url.search, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (url.pathname === '/api/v1/features') return json([{ id: 'workflow_state_iceberg', title: 'x', status: 'ok' }]);
      if (url.pathname === '/api/v1/workflow_state_iceberg') return json({ cluster_id: 'dev', schema: 's', items: [], total: 0 });
      if (url.pathname.startsWith('/api/v1/workflow_state_iceberg/history/')) return json({ workflow_id: 'nightly', as_of: null, items: versions, total: 2 });
      if (url.pathname === '/api/v1/workflow_state_iceberg/restore') {
        if (restoreStatus !== 200) return json({ detail: 'forbidden' }, restoreStatus);
        return json({ workflow_id: 'nightly', workflow_type: 'dag', restored_version: 1, new_version: 3, action: 'updated', content_hash: 'c' });
      }
      return json({ detail: 'not found' }, 404);
    }),
  );
}

function renderWith(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/workflows/history?id=nightly&type=dag']}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  calls.length = 0;
  restoreStatus = 200;
  mockFetch();
});
afterEach(() => {
  vi.unstubAllGlobals();
  resetExtensions();
});

describe('workflow_history_ui module', () => {
  it('declares the workflows/history page and registers the DAG history panel', () => {
    expect(mod.id).toBe('workflow_history_ui');
    expect(mod.path).toBe('workflows/history');
    expect(mod.section).toBe('Workflows');
    expect(getFeaturePanels('workflow.history').some((p) => p.id === 'workflow_history_ui')).toBe(true);
  });
});

describe('WorkflowHistory', () => {
  it('lists the timeline newest first with the cluster badge', async () => {
    renderWith(<WorkflowHistory workflowId="nightly" workflowType="dag" />);
    await screen.findByText('v2');
    const items = screen.getAllByRole('listitem');
    expect(items[0].textContent).toContain('v2');
    expect(screen.getByText('cluster: dev')).toBeTruthy();
    expect(calls.some((c) => c.url.startsWith('/api/v1/workflow_state_iceberg/history/nightly?') && c.url.includes('workflow_type=dag'))).toBe(true);
  });

  it('shows a JSON diff between the default From and To versions', async () => {
    renderWith(<WorkflowHistory workflowId="nightly" workflowType="dag" />);
    await screen.findByText('v1 → v2');
    const diff = screen.getByLabelText('JSON diff');
    expect(diff.textContent).toContain('+ ');
    expect(document.querySelector('.wh-added')?.textContent).toMatch(/^\+\d+$/);
    expect(document.querySelector('.wh-removed')?.textContent).toMatch(/^−\d+$/);
  });

  it('queries as-of when a timestamp is picked', async () => {
    renderWith(<WorkflowHistory workflowId="nightly" workflowType="dag" />);
    await screen.findByText('v2');
    fireEvent.change(screen.getByLabelText('View as of'), { target: { value: '2026-12-02T10:00' } });
    await waitFor(() => expect(calls.some((c) => c.url.includes('as_of='))).toBe(true));
    expect(screen.getByText(/Showing the definitions as they were at/)).toBeTruthy();
  });

  it('restores a version after confirmation and reports the new version', async () => {
    renderWith(<WorkflowHistory workflowId="nightly" workflowType="dag" />);
    await screen.findByText('v2');
    fireEvent.click(screen.getByRole('button', { name: 'Restore v2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm restore' }));
    await screen.findByText(/Restored v1 as new version v3/);
    const post = calls.find((c) => c.method === 'POST');
    expect(post?.body).toEqual({ workflow_id: 'nightly', version: 2, workflow_type: 'dag' });
  });

  it('explains when restore is refused for a non-admin', async () => {
    restoreStatus = 403;
    renderWith(<WorkflowHistory workflowId="nightly" workflowType="dag" />);
    await screen.findByText('v2');
    fireEvent.click(screen.getByRole('button', { name: 'Restore v2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm restore' }));
    await screen.findByText('Restore needs an admin account.');
  });
});

describe('Page', () => {
  it('reads the workflow from the query string', async () => {
    renderWith(<Page />);
    await screen.findByText('v2');
    expect(screen.getByLabelText('Workflow id')).toBeTruthy();
  });
});

describe('toIsoOrUndefined', () => {
  it('returns undefined for empty or invalid input', () => {
    expect(toIsoOrUndefined('')).toBeUndefined();
    expect(toIsoOrUndefined('not a date')).toBeUndefined();
    expect(toIsoOrUndefined('2026-12-02T10:00')).toMatch(/^2026-12-02T/);
  });
});
