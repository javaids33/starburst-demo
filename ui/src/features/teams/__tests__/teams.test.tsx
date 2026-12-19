import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import TeamsPage from '../Page';
import { ToastHost, _resetToasts } from '../../../shell/components';

const teamsPage = {
  items: [
    { id: 1, name: 'Unassigned', cost_center: null, monthly_budget_usd: null, oncall: null, member_count: 0, mapping_count: 0 },
    { id: 2, name: 'Finance', cost_center: 'CC-100', monthly_budget_usd: 2500, oncall: 'fin', member_count: 1, mapping_count: 1 },
  ],
  total: 2,
};

function renderPage(at = '/admin/teams?tab=teams') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <ToastHost />
        <TeamsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('teams page', () => {
  beforeEach(() => _resetToasts());

  it('lists teams from the API', async () => {
    mockFetch({ '/api/v1/teams': teamsPage });
    renderPage();
    expect(await screen.findByText('Finance')).toBeInTheDocument();
    expect(screen.getByText('CC-100')).toBeInTheDocument();
  });

  it('resolve tester calls /teams/resolve and shows the team', async () => {
    const f = mockFetch({
      '/api/v1/teams/resolve': { user: 'alice', team: 'Finance' },
      '/api/v1/teams': teamsPage,
    });
    renderPage('/admin/teams?tab=resolve');
    fireEvent.change(screen.getByLabelText('user'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByLabelText('tags'), { target: { value: 'team:Finance' } });
    fireEvent.click(screen.getByRole('button', { name: 'Resolve' }));
    expect(await screen.findByText('Finance', { selector: 'dd, td, span' })).toBeInTheDocument();
    const urls = f.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('/api/v1/teams/resolve?') && u.includes('user=alice') && u.includes('tags=team%3AFinance'))).toBe(true);
  });

  it('unmapped tab lists users with a map-user action', async () => {
    mockFetch({
      '/api/v1/teams/unmapped-users': {
        items: [{ user_name: 'bob', queries: 4, last_seen: null, sources: ['starkey-ui'], groups: ['analysts'], suggested: [] }],
        total: 1,
      },
      '/api/v1/teams': teamsPage,
    });
    renderPage('/admin/teams?tab=unmapped');
    expect(await screen.findByText('bob')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Map user' })).toBeInTheDocument();
  });

  it('shows the API error text in a toast when a write is refused', async () => {
    mockFetch({
      '/api/v1/teams/mappings': () => new Response(JSON.stringify({ detail: 'admin only' }), { status: 403 }),
      '/api/v1/teams': teamsPage,
    });
    renderPage('/admin/teams?tab=mappings');
    fireEvent.click(await screen.findByRole('button', { name: 'New mapping' }));
    const form = await screen.findByRole('form', { name: 'new mapping' });
    fireEvent.change(screen.getByLabelText('mapping team'), { target: { value: 'Finance' } });
    fireEvent.change(screen.getByLabelText('pattern'), { target: { value: 'alice' } });
    fireEvent.submit(form);
    await waitFor(() => expect(screen.getByText('admin only')).toBeInTheDocument());
  });
});
