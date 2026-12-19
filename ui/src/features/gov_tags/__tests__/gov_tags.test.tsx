import { beforeEach, describe, expect, it } from 'vitest';
import { screen, waitFor, render } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Suspense } from 'react';
import { getFeaturePanels, getTableBadges, getTableTabs, resetExtensions, TableExtensionsView } from '../../../shell/extensions';
import { mockFetch } from '../../../test/helpers';

const effective = {
  fqn: 'iceberg.demo.t',
  contacts: {
    owner: { value: 'alice', inherited_from: 'iceberg.demo' },
    team: { value: 'own-team', inherited_from: 'iceberg.demo.t' },
  },
  tags: { sensitivity: { value: 'pii', source: 'manual', inherited_from: 'iceberg.demo.t' } },
};

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <Suspense fallback="loading">{ui}</Suspense>
    </QueryClientProvider>,
  );
}

beforeEach(async () => {
  resetExtensions();
  // index.tsx registers at import; re-import after the reset
  const m = await import('../index');
  expect(m.default.id).toBe('gov_tags');
  const reg = await import('../../../shell/extensions');
  const Tab = (await import('../TagsTab')).default;
  const { OwnerBadges } = await import('../Badges');
  const { ContactCard } = await import('../ContactCard');
  reg.registerTableTab({ id: 'gov_tags', label: 'Tags & contacts', order: 40, Component: Tab });
  reg.registerTableBadge({ id: 'gov_tags', Component: OwnerBadges });
  reg.registerFeaturePanel('table.sidebar', { id: 'gov_tags.contact_card', Component: ContactCard });
});

describe('gov_tags UI', () => {
  it('registers a tab, badge and sidebar panel', () => {
    expect(getTableTabs({ catalog: 'c', schema: 's', table: 't', connector: 'postgresql' }).map((t) => t.label)).toContain('Tags & contacts');
    expect(getTableBadges().map((b) => b.id)).toContain('gov_tags');
    expect(getFeaturePanels('table.sidebar').map((p) => p.id)).toContain('gov_tags.contact_card');
  });

  it('tab shows tags, inherited badge and history', async () => {
    mockFetch({
      '/api/v1/gov_tags/objects/iceberg.demo.t/effective': effective,
      '/api/v1/gov_tags/objects/iceberg.demo.t/tags': { items: [{ id: 1, fqn: 'iceberg.demo.t', key: 'sensitivity', value: 'pii', source: 'manual', confidence: null }], total: 1 },
      '/api/v1/gov_tags/history': { items: [{ id: 1, fqn: 'iceberg.demo.t', key: 'contact.owner', old_value: null, new_value: 'alice', actor: 'bob', source: 'manual', ts: '2025-01-01T00:00:00Z' }], total: 1 },
    });
    wrap(<TableExtensionsView table={{ catalog: 'iceberg', schema: 'demo', table: 't' }} connector="iceberg" />);
    await waitFor(() => expect(screen.getByTestId('gt-inherited-owner').textContent).toContain('inherited from iceberg.demo'));
    expect(screen.queryByTestId('gt-inherited-team')).toBeNull();
    expect(screen.getByTestId('gt-tags').textContent).toContain('sensitivity: pii');
    await waitFor(() => expect(screen.getByTestId('gt-history').textContent).toContain('contact.owner'));
    expect(screen.getByTestId('gt-owner').textContent).toContain('alice');
    expect(screen.getByTestId('gt-sens').textContent).toBe('pii');
  });

  it('saving a contact PUTs only changed fields', async () => {
    const fetchFn = mockFetch({
      '/api/v1/gov_tags/objects/iceberg.demo.t/effective': effective,
      '/api/v1/gov_tags/objects/iceberg.demo.t/tags': { items: [], total: 0 },
      '/api/v1/gov_tags/history': { items: [], total: 0 },
    });
    wrap(<TableExtensionsView table={{ catalog: 'Iceberg', schema: 'demo', table: 't' }} connector="iceberg" />);
    const input = await screen.findByLabelText('Owner');
    await userEvent.type(input, 'carol');
    await userEvent.click(screen.getByText('Save contacts'));
    await waitFor(() => {
      const put = fetchFn.mock.calls.find((c) => (c[1] as RequestInit | undefined)?.method === 'PUT');
      expect(put).toBeTruthy();
      expect(JSON.parse((put![1] as RequestInit).body as string)).toEqual({ owner: 'carol' });
    });
  });

  it('contact card lists effective contacts', async () => {
    mockFetch({ '/api/v1/gov_tags/objects/iceberg.demo.t/effective': effective });
    const { ContactCard } = await import('../ContactCard');
    wrap(<ContactCard table={{ catalog: 'iceberg', schema: 'demo', table: 't' }} />);
    await waitFor(() => expect(screen.getByTestId('gt-contact-card').textContent).toContain('alice'));
  });
});

describe('suggestion queue', () => {
  it('filters, bulk-accepts and shows the LLM-not-configured state', async () => {
    const fetchFn = mockFetch({
      '/api/v1/gov_ai_fill/status': { llm_available: false, llm: { configured: false } },
      '/api/v1/gov_tags/suggestions/bulk': { done: [1, 2], missing: [] },
      '/api/v1/gov_tags/suggestions': {
        items: [
          { id: 1, fqn: 'iceberg.demo.a', field: 'contact.team', value: 'x', source: 'inferred', confidence: 0.8, rationale: 'r', status: 'pending', created_at: '' },
          { id: 2, fqn: 'iceberg.demo.b', field: 'contact.team', value: 'x', source: 'inferred', confidence: 0.6, rationale: 'r', status: 'pending', created_at: '' },
        ],
        total: 2,
      },
    });
    const Page = (await import('../Page')).default;
    wrap(<Page />);
    expect(await screen.findByTestId('gt-ai-unconfigured')).toBeTruthy();
    await userEvent.click(await screen.findByLabelText('select all'));
    await userEvent.click(screen.getByText('Accept selected (2)'));
    await waitFor(() => {
      const post = fetchFn.mock.calls.find((c) => String(c[0]).endsWith('/suggestions/bulk'));
      expect(JSON.parse(String((post?.[1] as RequestInit).body))).toEqual({ ids: [1, 2], verb: 'accept' });
    });
    await userEvent.type(screen.getByLabelText('filter schema'), 'iceberg.demo');
    await waitFor(() =>
      expect(fetchFn.mock.calls.some((c) => String(c[0]).includes('schema=iceberg.demo'))).toBe(true),
    );
  });
});
