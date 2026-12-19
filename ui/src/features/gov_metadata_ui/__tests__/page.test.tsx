import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { render } from '@testing-library/react';
import Page from '../Page';
import SuggestionsPage from '../SuggestionsPage';
import mod from '../index';

interface Call {
  method: string;
  path: string;
  params: URLSearchParams;
  body: unknown;
}

const SUGGESTIONS = [
  { id: 1, fqn: 'iceberg.demo.t', field: 'owner', value: 'alice', source: 'inferred', confidence: 1, rationale: 'top writer', status: 'pending', created_at: '2026-01-02T00:00:00Z' },
  { id: 2, fqn: 'iceberg.demo.u', field: 'team', value: 'data-eng', source: 'ai', confidence: 0.6, rationale: null, status: 'pending', created_at: '2026-01-01T00:00:00Z' },
  { id: 3, fqn: 'iceberg.demo.u', field: 'domain', value: 'sales', source: 'ai', confidence: 0.3, rationale: null, status: 'pending', created_at: '2025-12-01T00:00:00Z' },
];

const invRow = (fqn: string, level: string, extra: Record<string, unknown> = {}) => ({
  fqn,
  level,
  catalog: fqn.split('.')[0],
  schema_name: null,
  table_name: null,
  column_name: null,
  data_type: null,
  trino_comment: null,
  last_seen_at: null,
  dropped: false,
  ...extra,
});

let calls: Call[] = [];

function route(method: string, path: string, params: URLSearchParams): { status: number; json: unknown } {
  const ok = (json: unknown) => ({ status: 200, json });
  if (path === '/api/v1/features') {
    return ok([
      { id: 'gov_inventory', title: 'Inventory', status: 'ok' },
      { id: 'gov_owner_inference', title: 'Owner inference', status: 'ok' },
    ]);
  }
  if (path === '/api/v1/gov_inventory/objects') {
    const level = params.get('level');
    const catalog = params.get('catalog');
    const q = params.get('q');
    if (level === 'catalog') return ok({ items: [invRow('iceberg', 'catalog')], total: 1 });
    if (level === 'schema' && catalog === 'iceberg') return ok({ items: [invRow('iceberg.demo', 'schema', { schema_name: 'demo' })], total: 1 });
    if (level === 'table' && q === 'iceberg.demo.') {
      return ok({ items: [invRow('iceberg.demo.t', 'table', { schema_name: 'demo', table_name: 't' })], total: 1 });
    }
    if (level === 'view') return ok({ items: [], total: 0 });
    if (level === 'column' && q === 'iceberg.demo.t.') {
      return ok({ items: [invRow('iceberg.demo.t.id', 'column', { schema_name: 'demo', table_name: 't', column_name: 'id' })], total: 1 });
    }
    return ok({ items: [], total: 0 });
  }
  if (path === '/api/v1/gov_tags/objects/iceberg.demo.t/tags') return ok({ items: [], total: 0 });
  if (path === '/api/v1/gov_tags/objects/iceberg.demo.t/effective') {
    return ok({
      fqn: 'iceberg.demo.t',
      contacts: {
        owner: { value: 'alice', inherited_from: 'iceberg.demo' },
        support_channel: { value: 'https://chat.example.com/data', inherited_from: 'iceberg' },
      },
      tags: {},
    });
  }
  if (path === '/api/v1/gov_tags/objects/iceberg.demo.t/contacts') {
    if (method === 'PUT') return ok({ fqn: 'iceberg.demo.t', owner: 'carol', team: null, oncall: null, support_channel: null, source: 'manual' });
    return ok({ fqn: 'iceberg.demo.t', owner: null, team: null, oncall: null, support_channel: null, source: null });
  }
  if (path === '/api/v1/gov_tags/tags') return ok({ items: [{ key: 'sensitivity', value: 'pii' }], total: 1 });
  if (path === '/api/v1/gov_tags/history') return ok({ items: [], total: 0 });
  if (path === '/api/v1/gov_tags/suggestions') return ok({ items: SUGGESTIONS, total: SUGGESTIONS.length });
  if (/^\/api\/v1\/gov_tags\/suggestions\/\d+\/accept$/.test(path)) return ok({ applied: true, status: 'accepted' });
  if (path === '/api/v1/gov_owner_inference/writers') {
    return ok({ items: [{ fqn: 'iceberg.demo.t', user_name: 'alice', writes: 12, last_write_at: null, groups: [] }], total: 1 });
  }
  return { status: 404, json: { detail: `no route ${method} ${path}` } };
}

function installFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const u = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path: u.pathname, params: u.searchParams, body });
    const r = route(method, u.pathname, u.searchParams);
    return new Response(JSON.stringify(r.json), { status: r.status, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

function renderWith(ui: React.ReactElement, at: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  calls = [];
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('gov_metadata_ui registration', () => {
  it('registers the console and its nested suggestions page', () => {
    const mods = mod as unknown as { id: string; path: string; parent?: string }[];
    expect(mods.map((m) => m.path)).toEqual(['governance/metadata', 'governance/suggestions']);
    expect(mods[1].parent).toBe('gov_metadata_ui');
  });
});

describe('metadata console', () => {
  it('expands the lazy tree and selects a table into the detail panel', async () => {
    installFetch();
    const user = userEvent.setup();
    renderWith(<Page />, '/governance/metadata');
    await user.click(await screen.findByRole('button', { name: 'Expand iceberg' }));
    await user.click(await screen.findByRole('button', { name: 'Expand demo' }));
    await user.click(await screen.findByTitle('iceberg.demo.t'));
    expect(await screen.findByTestId('gm-panel-fqn')).toHaveTextContent('iceberg.demo.t');
  });

  it('untagged filter sends untagged=true to the inventory', async () => {
    installFetch();
    const user = userEvent.setup();
    renderWith(<Page />, '/governance/metadata');
    await screen.findByRole('button', { name: 'Expand iceberg' });
    await user.click(screen.getByRole('checkbox', { name: /untagged only/i }));
    await waitFor(() => {
      const roots = calls.filter((c) => c.path === '/api/v1/gov_inventory/objects' && c.params.get('level') === 'catalog');
      expect(roots.some((c) => c.params.get('untagged') === 'true')).toBe(true);
    });
  });

  it('contacts show inheritance, render http channels as links, and save only the changed field', async () => {
    installFetch();
    const user = userEvent.setup();
    renderWith(<Page />, '/governance/metadata?fqn=iceberg.demo.t&level=table');
    await user.click(await screen.findByRole('tab', { name: 'Contacts' }));
    expect(await screen.findByTestId('gm-inherited-owner')).toHaveTextContent('inherited from iceberg.demo');
    expect(screen.getByRole('link', { name: 'https://chat.example.com/data' })).toHaveAttribute('href', 'https://chat.example.com/data');
    expect(await screen.findByTestId('gm-writers')).toHaveTextContent('alice (12)');

    await user.type(screen.getByLabelText('Owner'), 'carol');
    await user.click(screen.getByRole('button', { name: 'Save contacts' }));
    await waitFor(() => {
      const put = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/contacts'));
      expect(put?.body).toEqual({ owner: 'carol' });
    });
  });
});

describe('suggestions page', () => {
  it('bulk accepts the selected suggestions after confirmation', async () => {
    installFetch();
    const user = userEvent.setup();
    renderWith(<SuggestionsPage />, '/governance/suggestions');
    await user.click(await screen.findByRole('checkbox', { name: 'Select iceberg.demo.t owner' }));
    await user.click(screen.getByRole('checkbox', { name: 'Select iceberg.demo.u team' }));
    await user.click(screen.getByRole('button', { name: 'Accept selected (2)' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Accept' }));
    await waitFor(() => {
      const posts = calls.filter((c) => c.method === 'POST').map((c) => c.path).sort();
      expect(posts).toEqual(['/api/v1/gov_tags/suggestions/1/accept', '/api/v1/gov_tags/suggestions/2/accept']);
    });
  });

  it('filters by source and shows confidence as a percentage', async () => {
    installFetch();
    const user = userEvent.setup();
    renderWith(<SuggestionsPage />, '/governance/suggestions');
    expect(await screen.findByText('60%')).toBeInTheDocument();
    await user.selectOptions(screen.getByRole('combobox', { name: 'Source' }), 'inferred');
    expect(screen.queryByText('60%')).toBeNull();
    expect(screen.getByText('100%')).toBeInTheDocument();
  });
});
