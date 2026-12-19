import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Page from './Page';
import mod from './index';
import { grantError } from './api';
import { setAuthMode } from '../../shell/api';

type Call = { method: string; path: string; body: unknown };
const calls: Call[] = [];
let grants = [{ team: 'Sales', catalog: 'iceberg', schema_name: 'team_sales', allow_write: true }];

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => {
  calls.length = 0;
  grants = [{ team: 'Sales', catalog: 'iceberg', schema_name: 'team_sales', allow_write: true }];
  setAuthMode('header');
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = new URL(String(input), 'http://localhost');
      const method = (init?.method ?? 'GET').toUpperCase();
      calls.push({ method, path: u.pathname, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (u.pathname === '/api/v1/workflow_rbac/grants' && method === 'GET') return json({ items: grants, total: grants.length });
      if (u.pathname === '/api/v1/workflow_rbac/grants' && method === 'POST') return json(JSON.parse(String(init?.body)));
      if (method === 'DELETE') return json({ deleted: true });
      if (u.pathname.endsWith('/bootstrap')) return json({ team: 'Ops', catalog: 'iceberg', schema: 'team_ops', sql: '', grant: {} });
      return json({ detail: 'not found' }, 404);
    }),
  );
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('workflow_rbac', () => {
  it('registers under Admin at admin/workflow-permissions', () => {
    expect(mod.section).toBe('Admin');
    expect(mod.path).toBe('admin/workflow-permissions');
  });

  it('validates grants like the API', () => {
    expect(grantError('Sales', 'iceberg', '*')).toBeNull();
    expect(grantError('', 'iceberg', 'x')).toMatch(/Team/);
    expect(grantError('a', 'ice berg', 'x')).toMatch(/Catalog/);
    expect(grantError('a', 'iceberg', 'x"y')).toMatch(/Schema/);
  });

  it('shows the self-asserted identity banner in header mode and lists grants', async () => {
    renderPage();
    expect(screen.getByRole('note').textContent).toMatch(/self-asserted/);
    expect(await screen.findByText('team_sales')).toBeTruthy();
  });

  it('hides the banner in session mode', async () => {
    setAuthMode('session');
    renderPage();
    await screen.findByText('team_sales');
    expect(screen.queryByRole('note')).toBeNull();
  });

  it('saves a grant and rejects invalid input client side', async () => {
    renderPage();
    await screen.findByText('team_sales');
    fireEvent.change(screen.getByLabelText('Team'), { target: { value: 'Ops' } });
    fireEvent.change(screen.getByLabelText('Schema'), { target: { value: 'bad schema' } });
    fireEvent.click(screen.getByText('Save grant'));
    expect((await screen.findByRole('alert')).textContent).toMatch(/Schema/);
    fireEvent.change(screen.getByLabelText('Schema'), { target: { value: 'Team_Ops' } });
    fireEvent.click(screen.getByText('Save grant'));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/grants'))).toBe(true));
    const post = calls.find((c) => c.method === 'POST')!;
    expect(post.body).toEqual({ team: 'Ops', catalog: 'iceberg', schema_name: 'team_ops', allow_write: true });
  });

  it('bootstraps a team and removes a grant', async () => {
    renderPage();
    await screen.findByText('team_sales');
    fireEvent.change(screen.getByLabelText('Team to bootstrap'), { target: { value: 'Ops' } });
    fireEvent.click(screen.getByText('Create team schema'));
    await waitFor(() => expect(calls.some((c) => c.path === '/api/v1/workflow_rbac/teams/Ops/bootstrap')).toBe(true));
    fireEvent.click(screen.getByLabelText('Remove grant Sales iceberg.team_sales'));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/v1/workflow_rbac/grants/Sales/iceberg/team_sales')).toBe(true),
    );
  });
});
