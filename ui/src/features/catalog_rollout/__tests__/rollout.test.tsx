import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import Page from '../Page';
import RunDetail from '../RunDetail';
import type { RolloutRun } from '../types';

const FEATURES = [{ id: 'catalog_rollout', title: 'Catalog rollouts', status: 'ok' }];
const DEF = {
  name: 'pg_a', connector: 'postgresql', current_version: 3, managed: true, desired_state: 'active',
  properties: { 'connection-url': 'jdbc:postgresql://db:5432/app', 'connection-user': 'bob', 'connection-password': '****' },
};
const CATALOGS = {
  items: [{ name: 'pg_a', connector: 'postgresql', live: true, managed: true, read_only: false, desired_state: 'active', current_version: 3, drift: 'in_sync' }],
  total: 1,
};
const TEMPLATES = {
  items: [
    {
      id: 'postgresql', connector: 'postgresql', label: 'postgresql',
      fields: [
        { key: 'connection-url', label: 'JDBC URL', type: 'string', secret: false, required: true, default: null },
        { key: 'connection-user', label: 'User', type: 'string', secret: false, required: false, default: null },
        { key: 'connection-password', label: 'Password', type: 'string', secret: true, required: false, default: null },
      ],
    },
  ],
};

function run(over: Partial<RolloutRun> = {}): RolloutRun {
  return {
    id: 5, catalog: 'pg_a', connector: 'postgresql', from_version: 3, to_version: 4, state: 'watching', policy: {},
    props: { 'connection-user': 'alice', 'connection-password': '****' }, note: null, requested_by: 'admin',
    started_at: '2026-01-01T00:00:00Z', phase_started_at: '2026-01-01T00:01:00Z', last_check_at: null, finished_at: null,
    reason: null,
    checks: [
      { ts: '2026-01-01T00:00:10Z', phase: 'canary', probe_sql: 'SHOW', ok: true, wall_ms: 120, error: null, error_rate: null, p95_wall_s: null },
      { ts: '2026-01-01T00:02:00Z', phase: 'watching', probe_sql: 'SHOW', ok: true, wall_ms: 300, error: null, error_rate: 0.01, p95_wall_s: 1.2 },
    ],
    ...over,
  };
}

function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc">{loc.search}</div>;
}

function wrap(at: string, el: JSX.Element) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="*" element={<>{el}<LocationProbe /></>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

// recharts' ResponsiveContainer needs ResizeObserver, which jsdom does not provide.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

afterEach(() => vi.unstubAllGlobals());

describe('catalog_rollout UI', () => {
  it('registers an Admin page at admin/rollouts', () => {
    expect(mod.id).toBe('catalog_rollout');
    expect(mod.section).toBe('Admin');
    expect(mod.path).toBe('admin/rollouts');
  });

  it('wizard walks the steps and posts only the changed property', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/catalogs_admin/connectors': TEMPLATES,
      '/api/v1/catalogs_admin/catalogs/pg_a': DEF,
      '/api/v1/catalogs_admin/catalogs': CATALOGS,
      '/api/v1/catalog_rollout/rollouts/9': run({ id: 9 }),
      '/api/v1/catalog_rollout/rollouts': (init?: RequestInit) => (init?.method === 'POST' ? run({ id: 9 }) : { items: [], total: 0 }),
    });
    wrap('/admin/rollouts?new=1', <Page />);
    const user = userEvent.setup();

    await screen.findByRole('option', { name: /pg_a/ });
    await user.selectOptions(screen.getByLabelText('Catalog'), 'pg_a');
    await user.click(screen.getByRole('button', { name: 'Next' }));
    const userInput = await screen.findByLabelText('connection-user');
    expect(userInput).toHaveValue('bob');
    await user.clear(userInput);
    await user.type(userInput, 'alice');
    // properties -> probes -> thresholds -> review
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await user.click(screen.getByRole('button', { name: 'Start rollout' }));

    await waitFor(() => expect(screen.getByTestId('loc')).toHaveTextContent('run=9'));
    const post = fetchFn.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === 'POST');
    expect(post).toBeDefined();
    const body = JSON.parse(String((post![1] as RequestInit).body));
    expect(body.catalog).toBe('pg_a');
    expect(body.properties).toEqual({ 'connection-user': 'alice' });
    expect(body.policy.probe_sql).toEqual(['SHOW SCHEMAS FROM {catalog}']);
    expect(body.policy.max_error_rate).toBe(0.05);
  });

  it('wizard blocks the thresholds step when a value is invalid', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/catalogs_admin/connectors': TEMPLATES,
      '/api/v1/catalogs_admin/catalogs/pg_a': DEF,
      '/api/v1/catalogs_admin/catalogs': CATALOGS,
      '/api/v1/catalog_rollout/rollouts': { items: [], total: 0 },
    });
    wrap('/admin/rollouts?new=1', <Page />);
    const user = userEvent.setup();
    await screen.findByRole('option', { name: /pg_a/ });
    await user.selectOptions(screen.getByLabelText('Catalog'), 'pg_a');
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByLabelText('connection-user');
    // properties -> probes -> thresholds
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await user.click(screen.getByRole('button', { name: 'Next' }));
    fireEvent.change(screen.getByLabelText('Max error rate'), { target: { value: '2' } });
    expect(screen.getByRole('alert')).toHaveTextContent('Max error rate');
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
  });

  it('run detail shows timeline, probe table and charts, and enables rollback while watching', async () => {
    mockFetch({ '/api/v1/features': FEATURES, '/api/v1/catalog_rollout/rollouts/5': run() });
    wrap('/admin/rollouts?run=5', <Page />);
    expect(await screen.findByText('Rollout #5: pg_a')).toBeInTheDocument();
    expect(screen.getByLabelText('Phase timeline')).toBeInTheDocument();
    expect(screen.getByLabelText('Error rate chart')).toBeInTheDocument();
    expect(screen.getByLabelText('p95 wall chart')).toBeInTheDocument();
    expect(screen.getByLabelText('Probe results')).toHaveTextContent('canary');
    expect(screen.getByTestId('rollback-button')).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Abort' })).toBeInTheDocument();
  });

  it('rollback is typed-name confirmed and posts to the rollback endpoint', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/catalog_rollout/rollouts/5/rollback': run({ state: 'rolled_back', reason: 'manual rollback by admin', finished_at: '2026-01-01T00:05:00Z' }),
      '/api/v1/catalog_rollout/rollouts/5': run(),
    });
    wrap('/admin/rollouts?run=5', <Page />);
    const user = userEvent.setup();
    await user.click(await screen.findByTestId('rollback-button'));
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Roll back' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Confirmation name'), 'pg_a');
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() =>
      expect(fetchFn.mock.calls.some(([u, init]) => String(u).endsWith('/rollouts/5/rollback') && (init as RequestInit)?.method === 'POST')).toBe(true),
    );
  });

  it('rollback is disabled once the rollout failed', async () => {
    mockFetch({ '/api/v1/features': FEATURES, '/api/v1/catalog_rollout/rollouts/5': run({ state: 'failed', reason: 'canary probes failed' }) });
    wrap('/admin/rollouts?run=5', <RunDetail id={5} onBack={() => {}} />);
    expect(await screen.findByTestId('rollback-button')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Abort' })).toBeNull();
  });
});

describe('catalog_rollout review fixes', () => {
  it('start is disabled with no property changes and the diff shows before/after', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/catalogs_admin/connectors': TEMPLATES,
      '/api/v1/catalogs_admin/catalogs/pg_a': DEF,
      '/api/v1/catalogs_admin/catalogs': CATALOGS,
      '/api/v1/catalog_rollout/rollouts': { items: [], total: 0 },
    });
    wrap('/admin/rollouts?new=1', <Page />);
    const user = userEvent.setup();
    await screen.findByRole('option', { name: /pg_a/ });
    await user.selectOptions(screen.getByLabelText('Catalog'), 'pg_a');
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByLabelText('connection-user');
    for (let i = 0; i < 3; i++) await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByRole('button', { name: 'Start rollout' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Back' }));
    await user.click(screen.getByRole('button', { name: 'Back' }));
    await user.click(screen.getByRole('button', { name: 'Back' }));
    const again = await screen.findByLabelText('connection-user');
    await user.clear(again);
    await user.type(again, 'alice');
    for (let i = 0; i < 3; i++) await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByRole('button', { name: 'Start rollout' })).toBeEnabled();
    expect(screen.getByLabelText('Property changes')).toHaveTextContent('bob');
    expect(screen.getByLabelText('Property changes')).toHaveTextContent('alice');
  });

  it('hides the rollback button once rolled back', async () => {
    mockFetch({ '/api/v1/features': FEATURES, '/api/v1/catalog_rollout/rollouts/5': run({ state: 'rolled_back', reason: 'x', finished_at: '2026-01-01T00:05:00Z' }) });
    wrap('/admin/rollouts?run=5', <RunDetail id={5} onBack={() => {}} />);
    await screen.findByTestId('run-state');
    expect(screen.queryByTestId('rollback-button')).toBeNull();
  });
});
