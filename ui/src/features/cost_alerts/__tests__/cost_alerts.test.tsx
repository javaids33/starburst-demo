import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';

const rule = { id: 1, scope: 'cluster', scope_value: '', kind: 'daily_budget', threshold: 10, enabled: true };
const alert = {
  id: 5, rule_id: 1, day: '2026-12-18', scope_value: '', observed: 11.5, threshold: 10,
  created_at: new Date().toISOString(), scope: 'cluster', kind: 'daily_budget',
};

function stub(features: unknown[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (u: string) => {
      const body = u.includes('/features')
        ? features
        : u.includes('/cost_alerts/rules')
          ? { items: [rule], total: 1 }
          : u.includes('/cost_alerts/alerts')
            ? { items: [alert], total: 1 }
            : {};
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('cost_alerts', () => {
  it('registers under Cost (cost_model) in Insights', () => {
    expect(mod.section).toBe('Insights');
    expect(mod.path).toBe('insights/cost-alerts');
    expect(mod.parent).toBe('cost_model');
  });

  it('shows rules and fired alerts when installed', async () => {
    stub([{ id: 'cost_alerts', title: 'Cost alerts', status: 'ok' }]);
    renderPage();
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Cost alerts' })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('button', { name: 'New rule' })).toBeInTheDocument());
    await waitFor(() => expect(screen.getAllByText('daily_budget').length).toBeGreaterThan(1));
    await waitFor(() => expect(screen.getByText('11.5')).toBeInTheDocument());
  });

  it('explains when the feature is not installed', async () => {
    stub([{ id: 'cost_alerts', title: 'Cost alerts', status: 'failed' }]);
    renderPage();
    await waitFor(() => expect(screen.getByText('Cost alerts are not installed')).toBeInTheDocument());
  });
});
