import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import { ToastHost, _resetToasts } from '../../../shell/components';
import { runSql } from '../../../shell/trino';
import EnvironmentsPage from '../Page';
import { EnvSwitcher } from '../EnvSwitcher';
import { validateEnv } from '../model';

const envs = {
  items: [
    {
      name: 'dev', kind: 'dev', trino_url: 'http://trino:8080', api_url: null, token_env: null,
      air_gapped: false, is_local: true, color: null,
    },
    {
      name: 'uat', kind: 'uat', trino_url: 'https://trino.uat.example.com', api_url: 'https://starkey.uat.example.com',
      token_env: 'STARKEY_UAT_TOKEN', air_gapped: false, is_local: false, color: '#3b82f6',
    },
  ],
  total: 2,
};

const features = [{ id: 'environments', title: 'Environments', status: 'ok' }];

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderPage() {
  return render(
    <QueryClientProvider client={client()}>
      <MemoryRouter>
        <ToastHost />
        <EnvironmentsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  _resetToasts();
  try {
    localStorage.clear();
  } catch {
    /* ignore */
  }
});

describe('environments page', () => {
  it('lists environments as cards and pings each one', async () => {
    mockFetch({
      '/api/v1/environments/envs/dev/ping': { ok: true, version: '484', features: ['teams', 'jobs'] },
      '/api/v1/environments/envs/uat/ping': { ok: false, version: null, features: [], error: 'trino unreachable: ConnectError' },
      '/api/v1/environments/envs': envs,
    });
    renderPage();
    const dev = await screen.findByRole('article', { name: 'Environment dev' });
    const uat = await screen.findByRole('article', { name: 'Environment uat' });
    expect(await within(dev).findByText(/Up · Trino 484 · 2 features/)).toBeInTheDocument();
    expect(await within(uat).findByText('Down')).toBeInTheDocument();
    expect(within(uat).getByText('https://trino.uat.example.com')).toBeInTheDocument();
  });

  it('keeps the local environment undeletable', async () => {
    mockFetch({
      '/api/v1/environments/envs/dev/ping': { ok: true, version: '484', features: [] },
      '/api/v1/environments/envs/uat/ping': { ok: true, version: '484', features: [] },
      '/api/v1/environments/envs': envs,
    });
    renderPage();
    const dev = await screen.findByRole('article', { name: 'Environment dev' });
    expect(within(dev).getByRole('button', { name: 'Delete' })).toBeDisabled();
  });

  it('shows a ping failure as Ping failed when the ping request errors', async () => {
    mockFetch({
      '/api/v1/environments/envs/dev/ping': () => new Response(JSON.stringify({ detail: 'boom' }), { status: 500 }),
      '/api/v1/environments/envs/uat/ping': { ok: true, version: '484', features: [] },
      '/api/v1/environments/envs': envs,
    });
    renderPage();
    const dev = await screen.findByRole('article', { name: 'Environment dev' });
    expect(await within(dev).findByText('Ping failed')).toBeInTheDocument();
  });
});

describe('env switcher', () => {
  const withFeature = (extra: Record<string, unknown> = {}) =>
    mockFetch({
      '/api/v1/features': features,
      '/api/v1/environments/envs': envs,
      '/api/v1/query': { query_id: 'q1', state: 'FINISHED', columns: [], rows: [], error: null },
      ...extra,
    });

  it('stores the chosen env in starkey.env and editor queries carry it', async () => {
    const f = withFeature();
    render(
      <QueryClientProvider client={client()}>
        <EnvSwitcher />
      </QueryClientProvider>,
    );
    const select = await screen.findByRole('combobox', { name: 'Environment' });
    fireEvent.change(select, { target: { value: 'uat' } });
    expect(localStorage.getItem('starkey.env')).toBe('uat');
    await runSql('select 1');
    const queryCall = f.mock.calls.find((c) => String(c[0]).endsWith('/api/v1/query'));
    expect(queryCall).toBeTruthy();
    expect(JSON.parse(String((queryCall![1] as RequestInit).body)).env).toBe('uat');
  });

  it('choosing the local env clears the stored choice so queries use the default path', async () => {
    localStorage.setItem('starkey.env', 'uat');
    withFeature();
    render(
      <QueryClientProvider client={client()}>
        <EnvSwitcher />
      </QueryClientProvider>,
    );
    const select = await screen.findByRole('combobox', { name: 'Environment' });
    expect((select as HTMLSelectElement).value).toBe('uat');
    fireEvent.change(select, { target: { value: 'dev' } });
    expect(localStorage.getItem('starkey.env')).toBeNull();
  });

  it('renders nothing when the environments feature is not installed', async () => {
    mockFetch({ '/api/v1/features': [] });
    const { container } = render(
      <QueryClientProvider client={client()}>
        <EnvSwitcher />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});

describe('validateEnv', () => {
  const base = { trino_url: 'https://trino.example.com', api_url: null, token_env: null, color: null };

  it('accepts a valid registration', () => {
    expect(validateEnv({ name: 'uat', ...base, token_env: 'STARKEY_UAT_TOKEN', color: '#3b82f6' })).toEqual([]);
  });

  it('rejects bad names, URLs, token values and colors', () => {
    expect(validateEnv({ name: 'Bad Name', ...base }).length).toBe(1);
    expect(validateEnv({ name: 'uat', ...base, trino_url: 'ftp://x' }).length).toBe(1);
    expect(validateEnv({ name: 'uat', ...base, token_env: 'abc123secret' }).length).toBe(1);
    expect(validateEnv({ name: 'uat', ...base, color: 'blue' }).length).toBe(1);
  });
});
