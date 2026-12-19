import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import NL2SQLEvalPage from '../Page';

const run = {
  id: 'r1',
  provider: 'stub',
  model: 'm',
  run_as: 'root',
  state: 'succeeded',
  total: 2,
  started_at: '2026-12-01T10:00:00Z',
  finished_at: '2026-12-01T10:01:00Z',
  accuracy: 0.5,
  validated_rate: 1,
  avg_latency_ms: 120,
  error: null,
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <NL2SQLEvalPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('nl2sql eval page', () => {
  it('shows an empty state when the feature is not installed', async () => {
    mockFetch({ '/api/v1/features': [] });
    renderPage();
    expect(await screen.findByText('NL2SQL evaluation is not available')).toBeTruthy();
  });

  it('lists runs and the results of the selected run', async () => {
    mockFetch({
      '/api/v1/features': [{ id: 'nl2sql_eval', title: 'NL2SQL eval', status: 'ok' }],
      '/api/v1/nl2sql_eval/runs/r1': {
        ...run,
        total_results: 1,
        results: [
          { case_id: 'tpch-01', question: 'How many customers?', gold_sql: 'x', generated_sql: 'SELECT 1',
            validated: true, match: true, error: null, latency_ms: 10 },
        ],
      },
      '/api/v1/nl2sql_eval/runs': { items: [run], total: 1 },
    });
    renderPage();
    await waitFor(() => expect(screen.getByText('How many customers?')).toBeTruthy());
    expect(screen.getByText('Start run')).toBeTruthy();
  });

  it('shows a provider banner, disables Start and hides accuracy for unscored runs', async () => {
    const none = { ...run, provider: 'none', accuracy: 0, validated_rate: 0 };
    mockFetch({
      '/api/v1/features': [{ id: 'nl2sql_eval', title: 'NL2SQL eval', status: 'ok' }],
      '/api/v1/nl2sql_eval/status': { configured: false, provider: 'none', model: null, message: 'No LLM provider configured.' },
      '/api/v1/nl2sql_eval/runs/r1': { ...none, total_results: 0, results: [] },
      '/api/v1/nl2sql_eval/runs': { items: [none], total: 1 },
    });
    renderPage();
    expect(await screen.findByText(/No LLM provider is configured/)).toBeTruthy();
    expect((screen.getByText('Start run') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByText('0.0%')).toBeNull();
  });
});
