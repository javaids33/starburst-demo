import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { Suspense } from 'react';
import { mockFetch } from '../../../test/helpers';
import { _resetToasts } from '../../../shell/components';
import mod from '../index';
import Page from '../Page';

const summary = {
  fields: ['owner', 'team', 'oncall', 'support_channel', 'description', 'sensitivity'],
  total: {
    tables: 3,
    covered: { owner: 2, team: 2, oncall: 0, support_channel: 2, description: 2, sensitivity: 3 },
    pct: { owner: 66.7, team: 66.7, oncall: 0, support_channel: 66.7, description: 66.7, sensitivity: 100 },
    overall_pct: 58.3,
  },
  catalogs: [],
  items: [
    {
      catalog: 'iceberg',
      schema: 'demo',
      schema_fqn: 'iceberg.demo',
      tables: 2,
      covered: { owner: 2, team: 2, oncall: 0, support_channel: 2, description: 2, sensitivity: 2 },
      pct: { owner: 100, team: 100, oncall: 0, support_channel: 100, description: 100, sensitivity: 100 },
      overall_pct: 83.3,
    },
    {
      catalog: 'hive',
      schema: 'raw',
      schema_fqn: 'hive.raw',
      tables: 1,
      covered: { owner: 0, team: 0, oncall: 0, support_channel: 0, description: 0, sensitivity: 1 },
      pct: { owner: 0, team: 0, oncall: 0, support_channel: 0, description: 0, sensitivity: 100 },
      overall_pct: 16.7,
    },
  ],
};

const gaps = {
  items: [
    {
      fqn: 'hive.raw.r',
      catalog: 'hive',
      schema_name: 'raw',
      table_name: 'r',
      missing: 'owner',
      values: { owner: null, team: null, oncall: null, support_channel: null, description: null, sensitivity: 'pii' },
    },
  ],
  total: 1,
  limit: 100,
  offset: 0,
  missing: 'owner',
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Suspense fallback="loading">
          <Page />
        </Suspense>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  _resetToasts();
});

describe('gov_coverage module', () => {
  it('registers under Governance with a nested nav entry', () => {
    expect(mod.id).toBe('gov_coverage');
    expect(mod.section).toBe('Governance');
    expect(mod.path).toBe('governance/coverage');
    expect(mod.parent).toBe('gov_tags');
  });
});

describe('gov_coverage page', () => {
  it('renders the summary, the schema bars and the gap table', async () => {
    mockFetch({
      '/api/v1/features': [{ id: 'gov_inventory', title: 'x', status: 'ok' }],
      '/api/v1/gov_coverage/summary': summary,
      '/api/v1/gov_coverage/gaps': gaps,
    });
    renderPage();
    expect(await screen.findByText('58.3%')).toBeTruthy();
    expect((await screen.findAllByText('iceberg.demo')).length).toBeGreaterThan(0);
    expect((await screen.findAllByText('hive.raw')).length).toBeGreaterThan(0);
    expect(await screen.findByText('hive.raw.r')).toBeTruthy();
  });

  it('reports fill features as not installed and disables the bulk fill', async () => {
    mockFetch({
      '/api/v1/features': [{ id: 'gov_inventory', title: 'x', status: 'ok' }],
      '/api/v1/gov_coverage/summary': summary,
      '/api/v1/gov_coverage/gaps': gaps,
    });
    renderPage();
    await screen.findByText('hive.raw.r');
    expect(await screen.findByText(/Fill features not installed/)).toBeTruthy();
    const button = screen.getByRole('button', { name: /Fill metadata for 1 table/ }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
  });

  it('shows a not-available state when the inventory feature is missing', async () => {
    mockFetch({
      '/api/v1/features': [],
      '/api/v1/gov_coverage/summary': () => new Response(JSON.stringify({ detail: 'nope' }), { status: 404 }),
      '/api/v1/gov_coverage/gaps': gaps,
    });
    renderPage();
    await waitFor(() => expect(screen.getByText('Coverage is not available')).toBeTruthy());
  });
});
