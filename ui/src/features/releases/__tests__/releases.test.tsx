import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import Page from '../Page';
import type { Release } from '../types';

const FEATURES = [{ id: 'releases', title: 'Releases', status: 'ok' }];

function rel(over: Partial<Release> = {}): Release {
  return {
    id: 7, name: 'Add reviewed_by', description: 'mart change', target_env: 'prod', catalog: 'iceberg', source_kind: 'ddl',
    state: 'planned', risk: 'medium', window_start: null, schedule_id: null, apply_count: 0, created_by: 'alice', approved_by: null,
    approved_at: null, planned_at: '2026-12-19T10:00:00Z', applied_at: null, finished_at: null, error: null,
    created_at: '2026-12-19T10:00:00Z', updated_at: '2026-12-19T10:00:00Z', can_admin: true,
    summary: { steps: 2, errors: 0, warnings: 1, objects: 1, owners: ['bob'], downstream_total: 3, validator: 'sql_lint' },
    impact: [{
      fqn: 'iceberg.finance_mart.t', kinds: ['add_column', 'replace_view'], exists: true, risk: 'medium', reasons: ['3 downstream object(s) depend on it'],
      queries_7d: 40, queries_30d: 120, users_7d: 5, last_read: '2026-12-18T00:00:00Z',
      downstream: [{ fqn: 'iceberg.finance_mart.v', kind: 'view', distance: 1, owner: 'bob', queries_7d: 9 }], downstream_total: 3,
      consumers: [{ name: 'tableau', kind: 'dashboard' }], owners: ['bob'], contacts: {},
    }],
    steps: [
      { id: 1, idx: 0, kind: 'add_column', object_fqn: 'iceberg.finance_mart.t', sql: 'ALTER TABLE iceberg.finance_mart.t ADD COLUMN c varchar', risk: 'low',
        findings: [], before_text: 'a int', after_text: 'a int\nc varchar', status: 'pending', error: null, query_id: null, rollback_info: null },
      { id: 2, idx: 1, kind: 'replace_view', object_fqn: 'iceberg.finance_mart.v', sql: 'CREATE OR REPLACE VIEW iceberg.finance_mart.v AS SELECT 1', risk: 'medium',
        findings: [{ severity: 'warning', message: 'view changes shape' }], before_text: 'SELECT 0', after_text: 'SELECT 1', status: 'pending', error: null, query_id: null, rollback_info: null },
    ],
    events: [
      { id: 1, ts: '2026-12-19T10:00:00Z', actor: 'alice', event: 'created', detail: 'ddl source' },
      { id: 2, ts: '2026-12-19T10:01:00Z', actor: 'alice', event: 'planned', detail: '2 step(s)' },
    ],
    ...over,
  };
}

function wrap(at: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}><Page /></MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('releases UI', () => {
  it('registers a Workflows page', () => {
    expect(mod.id).toBe('releases');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/releases');
  });

  it('lists releases with state counts and an upcoming panel', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/releases': {
        items: [
          rel({ id: 1, name: 'Applied one', state: 'applied', risk: 'low' }),
          rel({ id: 2, name: 'Tomorrow six', state: 'scheduled', window_start: '2026-12-20T06:00:00Z' }),
        ],
        total: 2, counts: { applied: 1, scheduled: 1 }, can_admin: true,
      },
    });
    wrap('/workflows/releases');
    const upcoming = await screen.findByRole('region', { name: 'Upcoming releases' });
    expect(within(upcoming).getByText('2026-12-20 06:00 UTC')).toBeInTheDocument();
    expect(within(upcoming).getByText('Tomorrow six')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /scheduled 1/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /applied 1/ })).toBeInTheDocument();
    expect(await screen.findByText('Applied one')).toBeInTheDocument();
  });

  it('shows the plan, impact and approves a clean plan', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/releases/7/approve': (init?: RequestInit) => (init?.method === 'POST' ? rel({ state: 'approved' }) : {}),
      '/api/v1/releases/7': rel(),
    });
    wrap('/workflows/releases?id=7');
    const user = userEvent.setup();
    expect(await screen.findByText('Add reviewed_by')).toBeInTheDocument();
    const steps = await screen.findByRole('table', { name: 'Plan steps' });
    expect(within(steps).getByText('replace view')).toBeInTheDocument();
    expect(within(steps).getByText('1 warning')).toBeInTheDocument();
    await user.click(within(steps).getByRole('button', { name: 'replace view' }));
    expect(screen.getByText(/view changes shape/)).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /Impact/ }));
    const imp = screen.getByRole('region', { name: 'Impact of iceberg.finance_mart.t' });
    expect(within(imp).getByText(/40 reads in 7d by 5 user/)).toBeInTheDocument();
    expect(within(imp).getByText('iceberg.finance_mart.v')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Timeline' }));
    const tl = screen.getByRole('list', { name: 'Timeline' });
    expect(within(tl).getByText('planned')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(fetchFn.mock.calls.some((c) => String(c[0]).endsWith('/releases/7/approve') && (c[1] as RequestInit)?.method === 'POST')).toBe(true));
  });

  it('blocks approval with validation errors and disables admin actions for non-admins', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/releases/7': rel({ summary: { steps: 1, errors: 2, warnings: 0, objects: 1 }, can_admin: false }),
    });
    wrap('/workflows/releases?id=7');
    expect(await screen.findByText(/2 validation error\(s\)/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Plan' })).toBeEnabled();
  });

  it('schedules an approved release at the default tomorrow 06:00 UTC window', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/releases/7/schedule': rel({ state: 'scheduled', window_start: '2026-12-20T06:00:00Z' }),
      '/api/v1/releases/7': rel({ state: 'approved' }),
    });
    wrap('/workflows/releases?id=7');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Schedule' }));
    const input = screen.getByLabelText('Apply window') as HTMLInputElement;
    expect(input.value).toMatch(/T06:00$/);
    await user.click(within(screen.getByRole('group', { name: 'Schedule apply window' })).getByRole('button', { name: 'Schedule' }));
    await waitFor(() => {
      const call = fetchFn.mock.calls.find((c) => String(c[0]).endsWith('/releases/7/schedule'));
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call![1] as RequestInit).body)).window_start).toMatch(/T06:00:00Z$/);
    });
  });

  it('rollback needs the release name typed, and applied releases offer nothing else', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/releases/7/rollback': rel({ state: 'applying' }),
      '/api/v1/releases/7': rel({ state: 'applied' }),
    });
    wrap('/workflows/releases?id=7');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Roll back' }));
    const dialog = await screen.findByRole('dialog', { name: 'Roll back release' });
    const dialogBtn = within(dialog).getByRole('button', { name: 'Roll back' });
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(dialogBtn).toBeDisabled();
    await user.type(within(dialog).getByRole('textbox'), 'Add reviewed_by');
    expect(dialogBtn).toBeEnabled();
    await user.click(dialogBtn);
    await waitFor(() => expect(fetchFn.mock.calls.some((c) => String(c[0]).endsWith('/releases/7/rollback'))).toBe(true));
  });

  it('renders a unified diff on the Diff tab', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/releases/7/diff': { items: [{ idx: 0, kind: 'add_column', object_fqn: 'iceberg.finance_mart.t', sql: '', before: 'a int', after: 'a int\nc varchar', unified: '--- before\n+++ after\n@@ -1 +1,2 @@\n a int\n+c varchar' }] },
      '/api/v1/releases/7': rel(),
    });
    wrap('/workflows/releases?id=7');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('tab', { name: 'Diff' }));
    const region = await screen.findByRole('region', { name: 'Diff of step 1' });
    expect(within(region).getByText('+c varchar')).toHaveClass('add');
  });
});
