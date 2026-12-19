import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';

const flag = {
  id: 1, consumer_id: 1, consumer_label: 'Sales board', fqn: 'iceberg.s.t', column_name: 'email', sensitivity: 'pii',
  reason: 'audience scope org exceeds team allowed for pii', first_seen: new Date().toISOString(),
  last_seen: new Date().toISOString(), status: 'open', waiver_reason: null,
};

afterEach(() => vi.unstubAllGlobals());

describe('gov_audience_flagging', () => {
  it('registers in Governance', () => {
    expect(mod.section).toBe('Governance');
    expect(mod.path).toBe('governance/exposure');
  });
  it('renders the flag inbox', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ items: [flag], total: 1 }), { status: 200 })));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <Page />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText('Sales board')).toBeInTheDocument());
    expect(screen.getByText('Waive')).toBeInTheDocument();
  });
});
