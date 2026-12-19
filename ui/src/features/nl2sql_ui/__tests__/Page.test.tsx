import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import Page from '../Page';
import mod from '../index';

vi.mock('@monaco-editor/react', () => ({
  default: (p: { value?: string }) => <pre data-testid="monaco">{p.value}</pre>,
  DiffEditor: () => null,
}));

const SQL = 'SELECT nation.name FROM tpch.tiny.nation';
const ASK = {
  id: 'h1',
  sql: SQL,
  explanation: 'Lists nation names.',
  validated: true,
  attempts: 1,
  tables: ['tpch.tiny.nation'],
  provider: 'stub',
  latency_ms: 12,
  conversation_id: 'c1',
};
const HISTORY = {
  items: [
    { id: 'old1', question: 'old question', sql: 'SELECT 2', validated: false, provider: 'stub', latency_ms: 3, feedback: 0, created_at: '2026-12-01T00:00:00Z' },
  ],
  total: 1,
};
const FEATURES = [{ id: 'nl2sql_assistant', title: 'NL', status: 'ok' }];

function renderPage(at = '/query/ask') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  function Where() {
    const loc = useLocation();
    return <div data-testid="where">{loc.pathname + loc.search}</div>;
  }
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="/query/ask" element={<><Page /><Where /></>} />
          <Route path="/query" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function bodyOf(fn: ReturnType<typeof vi.fn>, path: string): Record<string, unknown>[] {
  return fn.mock.calls
    .filter(([u, init]) => String(u).includes(path) && (init as RequestInit | undefined)?.method === 'POST')
    .map(([, init]) => JSON.parse(String((init as RequestInit).body)) as Record<string, unknown>);
}

afterEach(() => vi.unstubAllGlobals());

describe('nl2sql_ui module', () => {
  it('registers under the Query section at query/ask, nested under query_editor', () => {
    expect(mod.id).toBe('nl2sql_ui');
    expect(mod.section).toBe('Query');
    expect(mod.path).toBe('query/ask');
    expect(mod.parent).toBe('query_editor');
  });
});

describe('nl2sql_ui Page', () => {
  it('asks with Ctrl+Enter, shows SQL and a validated badge, and opens the SQL in the editor', async () => {
    const fn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/nl2sql_assistant/history': HISTORY,
      '/api/v1/nl2sql_assistant/ask': ASK,
    });
    renderPage();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Question'), 'nation names{Control>}{Enter}{/Control}');
    const answer = await screen.findByTestId('nl-answer');
    expect(answer).toHaveTextContent('Validated');
    expect(screen.getByTestId('monaco')).toHaveTextContent(SQL);
    expect(answer).toHaveTextContent('tpch.tiny.nation');
    expect(bodyOf(fn, '/nl2sql_assistant/ask')[0]).toMatchObject({ question: 'nation names' });

    await user.click(screen.getByRole('button', { name: 'Open in editor' }));
    expect(screen.getByTestId('where')).toHaveTextContent(`/query?${new URLSearchParams({ sql: SQL }).toString()}`);
  });

  it('runs a preview wrapped in a 100-row LIMIT and renders the rows', async () => {
    const fn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/nl2sql_assistant/history': HISTORY,
      '/api/v1/nl2sql_assistant/ask': ASK,
      '/api/v1/query': { query_id: 'q9', state: 'FINISHED', columns: [{ name: 'name', type: 'varchar' }], rows: [['ALGERIA'], ['ARGENTINA']], next_token: null, error: null },
    });
    renderPage();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Question'), 'nation names');
    await user.click(screen.getByRole('button', { name: 'Ask' }));
    await screen.findByTestId('nl-answer');
    await user.click(screen.getByRole('button', { name: 'Run and preview' }));
    const preview = await screen.findByTestId('nl-preview');
    expect(preview).toHaveTextContent('2 rows (preview, max 100)');
    expect(preview).toHaveTextContent('ALGERIA');
    const sent = bodyOf(fn, '/api/v1/query');
    expect(sent[0].sql).toBe(`SELECT * FROM (\n${SQL}\n) LIMIT 100`);
    expect(sent[0].source).toBe('console-nl2sql_ui');
  });

  it('shows a provider banner on 503', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/nl2sql_assistant/history': HISTORY,
      '/api/v1/nl2sql_assistant/ask': () => new Response(JSON.stringify({ detail: 'LLM gateway is not available' }), { status: 503 }),
    });
    renderPage();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Question'), 'anything');
    await user.click(screen.getByRole('button', { name: 'Ask' }));
    expect((await screen.findAllByRole('alert'))[0]).toHaveTextContent('LLM gateway is not available');
    expect(screen.getAllByText('anything').length).toBeGreaterThan(0);
  });

  it('warns on load and disables Ask when no provider is configured', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/nl2sql_assistant/history': HISTORY,
      '/api/v1/llm_gateway/status': { provider: 'none', configured: false, message: 'No LLM provider configured. Set CONSOLE_LLM_PROVIDER' },
    });
    renderPage();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Question'), 'anything');
    expect(await screen.findByRole('alert')).toHaveTextContent('No LLM provider configured');
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled();
  });

  it('sends thumbs-up feedback for the answer', async () => {
    const fn = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/nl2sql_assistant/history': HISTORY,
      '/api/v1/nl2sql_assistant/ask': ASK,
      '/api/v1/nl2sql_assistant/feedback': { id: 'h1', value: 1 },
    });
    renderPage();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Question'), 'nation names');
    await user.click(screen.getByRole('button', { name: 'Ask' }));
    await user.click(await screen.findByRole('button', { name: 'Thumbs up' }));
    await waitFor(() => expect(bodyOf(fn, '/nl2sql_assistant/feedback')).toEqual([{ id: 'h1', value: 1 }]));
  });

  it('loads a history row into the answer pane', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/nl2sql_assistant/history': HISTORY,
    });
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /old question/ }));
    expect(await screen.findByTestId('nl-answer')).toHaveTextContent('Not validated');
  });

  it('disables Ask when the question is empty', async () => {
    mockFetch({ '/api/v1/features': FEATURES, '/api/v1/nl2sql_assistant/history': HISTORY });
    renderPage();
    expect(await screen.findByRole('button', { name: 'Ask' })).toBeDisabled();
  });

  it('shows a not-installed message when the feature is absent', async () => {
    mockFetch({ '/api/v1/features': [] });
    renderPage();
    expect(await screen.findByText('NL to SQL is not installed')).toBeInTheDocument();
  });
});
