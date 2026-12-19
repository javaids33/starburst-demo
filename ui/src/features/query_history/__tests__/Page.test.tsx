import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mockFetch, renderApp } from '../../../test/helpers';
import QueryHistoryPage from '../Page';

const features = [{ id: 'query_history', title: 'Query history', status: 'ok' }];
const events = {
  items: [
    {
      query_id: 'q1',
      end_time: '2026-12-18T10:00:00Z',
      state: 'FAILED',
      user_name: 'alice',
      source: 'console-ui',
      query_type: 'SELECT',
      wall_s: 1.5,
      cpu_s: 0.5,
      physical_input_bytes: 2048,
      error_code: 'SYNTAX_ERROR',
      sql: 'select * from nation',
    },
  ],
  total: 1,
};
const summary = {
  since: '24h',
  counts_by_state: { FINISHED: 3, FAILED: 1 },
  by_source: [],
  by_user: [],
  top_slowest: [{ query_id: 'q1', user_name: 'alice', source: 'console-ui', state: 'FAILED', wall_s: 1.5, end_time: null, sql: 'select 1' }],
  top_errors: [],
};
const errors = {
  items: [{ error_code: 'SYNTAX_ERROR', error_type: 'USER_ERROR', count: 1, sample_query_id: 'q1', sample_message: 'line 1: bad' }],
};

afterEach(() => vi.unstubAllGlobals());

describe('QueryHistoryPage', () => {
  it('renders stats, the paged query table and sends since/offset/q to the API', async () => {
    const fn = mockFetch({
      '/api/v1/features': features,
      '/api/v1/query_events': events,
      '/api/v1/query_history/summary': summary,
      '/api/v1/query_history/errors/top': errors,
    });
    renderApp([], '/insights/queries', <QueryHistoryPage />);
    expect(await screen.findByText('select * from nation')).toBeInTheDocument();
    expect(screen.getByText('25.0%')).toBeInTheDocument(); // failure rate 1 of 4
    const urls = fn.mock.calls.map((c) => String(c[0]));
    const listUrl = urls.find((u) => u.startsWith('/api/v1/query_events')) ?? '';
    expect(listUrl).toContain('since=24h');
    expect(listUrl).toContain('limit=50');
    expect(listUrl).toContain('offset=0');
    expect(listUrl).toContain('internal=false');
  });

  it('shows the failures tab with sample query ids', async () => {
    mockFetch({
      '/api/v1/features': features,
      '/api/v1/query_events': events,
      '/api/v1/query_history/summary': summary,
      '/api/v1/query_history/errors/top': errors,
    });
    renderApp([], '/insights/queries', <QueryHistoryPage />);
    await screen.findByText('select * from nation');
    fireEvent.click(screen.getByRole('tab', { name: 'Failures' }));
    expect(await screen.findByText('line 1: bad')).toBeInTheDocument();
    expect(screen.getByText('SYNTAX_ERROR', { selector: 'td,.sk-cell' })).toBeInTheDocument();
  });

  it('says so when the feature is not installed', async () => {
    mockFetch({ '/api/v1/features': [{ id: 'query_history', title: 'x', status: 'failed' }] });
    renderApp([], '/insights/queries', <QueryHistoryPage />);
    await waitFor(() => expect(screen.getByText('Query history is not available')).toBeInTheDocument());
  });
});
