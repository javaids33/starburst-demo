import { render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Page from '../Page';
import mod from '../index';
import { fmtRate, healthState, rateTone, sortCatalogs, type CatalogItem } from '../model';

if (!('ResizeObserver' in globalThis)) {
  (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const NOW = '2026-12-18T12:00:00+00:00';

function item(catalog: string, over: Partial<CatalogItem> & { ok?: boolean; rate?: number; queries?: number } = {}): CatalogItem {
  const ok = over.ok ?? true;
  return {
    catalog,
    opted_out: over.opted_out ?? false,
    probe: over.probe !== undefined ? over.probe : { ts: NOW, ok, latency_ms: 12, error: ok ? null : 'catalog is offline' },
    window: {
      minutes: 60,
      queries: over.queries ?? 10,
      failures_external: 0,
      failures_user: 1,
      rate: over.rate ?? 0,
      p95_wall_s: 2.5,
    },
  };
}

function mockApi(catalogs: CatalogItem[]) {
  const fetchMock = vi.fn(async (u: string) => {
    if (u.includes('/series')) {
      const items = Array.from({ length: 60 }, (_, i) => ({
        bucket: NOW,
        queries: i % 3,
        failures_external: 0,
        failures_user: 0,
        rate: 0,
        p95_wall_s: null,
      }));
      return new Response(JSON.stringify({ catalog: 'x', minutes: 60, items }), { status: 200 });
    }
    if (u.includes('/probe')) {
      return new Response(JSON.stringify({ catalog: 'pg', ts: NOW, ok: true, latency_ms: 5, error: null }), { status: 200 });
    }
    if (u.includes('/catalogs')) {
      return new Response(JSON.stringify({ items: catalogs, total: catalogs.length }), { status: 200 });
    }
    return new Response('{}', { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <Page />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('connector_health model', () => {
  it('derives badge state from the latest probe', () => {
    expect(healthState(null)).toBe('UNKNOWN');
    expect(healthState({ ts: NOW, ok: true, latency_ms: 1, error: null })).toBe('OK');
    expect(healthState({ ts: NOW, ok: false, latency_ms: 1, error: 'x' })).toBe('FAILED');
  });

  it('formats rates and tones, with no traffic shown as a dash', () => {
    expect(fmtRate(0.25, 8)).toBe('25.0%');
    expect(fmtRate(0, 0)).toBe('\u2014');
    expect(rateTone(0, 0)).toBe('none');
    expect(rateTone(0.005, 100)).toBe('ok');
    expect(rateTone(0.02, 100)).toBe('warn');
    expect(rateTone(0.2, 10)).toBe('bad');
  });

  it('puts failing probes first, then higher error rates', () => {
    const sorted = sortCatalogs([
      item('zeta', { rate: 0 }),
      item('alpha', { ok: false }),
      item('beta', { rate: 0.3 }),
      item('gamma', { rate: 0.01 }),
    ]);
    expect(sorted.map((c) => c.catalog)).toEqual(['alpha', 'beta', 'gamma', 'zeta']);
  });

  it('registers the Observability page at observability/connectors', () => {
    expect(mod.id).toBe('connector_health');
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/connectors');
  });
});

describe('connector_health page', () => {
  it('renders one card per catalog with a failing probe and external-only error rate', async () => {
    mockApi([item('iceberg', { rate: 0 }), item('pg', { ok: false, rate: 0.5, queries: 4 })]);
    const { container } = renderPage();

    const pgCard = await waitFor(() => {
      const el = container.querySelector('[data-catalog="pg"]') as HTMLElement | null;
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    expect(within(pgCard).getByText('FAILED')).toBeInTheDocument();
    expect(within(pgCard).getByText('catalog is offline')).toBeInTheDocument();
    expect(within(pgCard).getByText('50.0%')).toBeInTheDocument();
    expect(within(pgCard).getByText('p95 wall')).toBeInTheDocument();

    const ice = container.querySelector('[data-catalog="iceberg"]') as HTMLElement;
    expect(within(ice).getByText('OK')).toBeInTheDocument();
    expect(within(ice).getByText('user errors')).toBeInTheDocument();
    expect(screen.getByLabelText('window')).toHaveValue('60');
  });

  it('shows the empty state when no catalogs are returned', async () => {
    mockApi([]);
    renderPage();
    expect(await screen.findByText('No catalogs yet')).toBeInTheDocument();
  });

  it('runs a probe on demand from the card', async () => {
    const fetchMock = mockApi([item('pg')]);
    const { container } = renderPage();
    const card = await waitFor(() => {
      const el = container.querySelector('[data-catalog="pg"]') as HTMLElement | null;
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    within(card).getByRole('button', { name: 'Probe now' }).click();
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith('/catalogs/pg/probe'))).toBe(true),
    );
  });
});
