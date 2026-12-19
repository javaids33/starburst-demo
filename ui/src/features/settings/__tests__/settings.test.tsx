import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import { currentSessionDefaults, sameOverrides, setCachedSessionDefaults, withOverride, withoutOverride } from '../model';
import mod from '../index';
import Page from '../Page';

const PREFS = {
  user: 'anonymous',
  prefs: {
    theme: 'system',
    default_catalog: null,
    default_schema: null,
    editor_font_size: 13,
    session_defaults: { query_max_run_time: '30m' },
  },
};

const PROPS = {
  total: 3,
  items: [
    { name: 'query_max_run_time', value: '100.00d', default: '100.00d', type: 'varchar', description: 'Maximum run time' },
    { name: 'join_distribution_type', value: 'AUTOMATIC', default: 'AUTOMATIC', type: 'varchar', description: 'Join type' },
    { name: 'spill_enabled', value: 'false', default: 'false', type: 'boolean', description: 'Spill to disk' },
  ],
};

const ABOUT = {
  versions: { console_api: '0.1.0', trino: '484' },
  environment: 'dev',
  auth_mode: 'header',
  public_trino_url: 'http://localhost:8080',
  features: [{ id: 'settings', title: 'Settings', status: 'ok', error: null }],
  features_ok: 1,
  links: { trino_ui: 'http://localhost:8080/ui', api_docs: '/docs' },
};

function renderPage(at = '/admin/settings') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  setCachedSessionDefaults({});
});

describe('settings model', () => {
  it('overrides add, replace and remove entries', () => {
    const a = withOverride({}, 'query_max_run_time', '1h');
    expect(a).toEqual({ query_max_run_time: '1h' });
    expect(withoutOverride(a, 'query_max_run_time')).toEqual({});
    expect(a).toEqual({ query_max_run_time: '1h' });
  });

  it('compares overrides regardless of key order', () => {
    expect(sameOverrides({ a: '1', b: '2' }, { b: '2', a: '1' })).toBe(true);
    expect(sameOverrides({ a: '1' }, { a: '2' })).toBe(false);
    expect(sameOverrides({ a: '1' }, {})).toBe(false);
  });

  it('exposes the cached session defaults as a copy', () => {
    setCachedSessionDefaults({ query_max_run_time: '30m' });
    const got = currentSessionDefaults();
    got.query_max_run_time = 'changed';
    expect(currentSessionDefaults()).toEqual({ query_max_run_time: '30m' });
  });
});

describe('settings module', () => {
  it('is an Admin page at admin/settings and registers its session provider', async () => {
    expect(mod.id).toBe('settings');
    expect(mod.section).toBe('Admin');
    expect(mod.path).toBe('admin/settings');
    const { collectSessionProperties } = await import('../../../shell/extensions');
    // the provider is registered at import time; it reports the cache (empty until prefs load)
    expect(collectSessionProperties()).toEqual(currentSessionDefaults());
  });
});

describe('settings page', () => {
  it('shows the profile form with saved values', async () => {
    mockFetch({ '/api/v1/settings/prefs': PREFS, '/api/v1/settings/session-properties': PROPS, '/api/v1/settings/about': ABOUT });
    renderPage('/admin/settings?tab=profile');
    expect(await screen.findByText('Save preferences')).toBeTruthy();
    expect((screen.getByLabelText(/Editor font size/) as HTMLInputElement).value).toBe('13');
  });

  it('lists session properties and saves an override', async () => {
    const fn = mockFetch({
      '/api/v1/settings/prefs': PREFS,
      '/api/v1/settings/session-properties': PROPS,
      '/api/v1/settings/about': ABOUT,
    });
    renderPage('/admin/settings?tab=session');
    expect(await screen.findByText('join_distribution_type')).toBeTruthy();
    expect(screen.getByText('query_max_run_time')).toBeTruthy();

    fireEvent.click(screen.getByLabelText('Override join_distribution_type'));
    const input = screen.getByLabelText('Value of join_distribution_type') as HTMLInputElement;
    expect(input.value).toBe('AUTOMATIC');
    fireEvent.change(input, { target: { value: 'BROADCAST' } });
    fireEvent.click(screen.getByText('Save session defaults'));

    await waitFor(() => {
      const put = fn.mock.calls.find((c) => (c[1] as RequestInit | undefined)?.method === 'PUT');
      expect(put).toBeTruthy();
      expect(JSON.parse(String((put![1] as RequestInit).body))).toEqual({
        session_defaults: { query_max_run_time: '30m', join_distribution_type: 'BROADCAST' },
      });
    });
  });

  it('renders the About page with feature statuses', async () => {
    mockFetch({ '/api/v1/settings/prefs': PREFS, '/api/v1/settings/session-properties': PROPS, '/api/v1/settings/about': ABOUT });
    renderPage('/admin/settings?tab=about');
    expect(await screen.findByText('Trino Console API')).toBeTruthy();
    expect(screen.getByText('484')).toBeTruthy();
    expect(screen.getByText('settings')).toBeTruthy();
  });
});
