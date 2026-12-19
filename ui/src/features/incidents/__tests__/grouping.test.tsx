import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Page from '../Page';
import { DEFAULT_FILTERS, activeFilterCount, drillPatch, noiseLabel, toParams } from '../model';

const NOW = new Date().toISOString();
const bucket = { incidents: 3, occurrences: 9, open: 2, critical: 1, last_seen_at: NOW };

function row(id: number, over: Record<string, unknown> = {}) {
  return {
    id, fqn: 'iceberg.analytics.orders', kind: 'write_failed', severity: 'critical', title: `Write ${id} failed`,
    detail: {}, dedup_key: `k${id}`, status: 'open', source_feature: 'incidents', opened_at: NOW, last_seen_at: NOW,
    count: 2, acked_by: null, resolved_at: null, resolution: null, team: 'finance', noise: false, ...over,
  };
}

function mockApi() {
  const fetchMock = vi.fn(async (u: string) => {
    const url = String(u);
    if (url.includes('/incidents/summary')) {
      const showNoise = url.includes('show_noise=true');
      return new Response(
        JSON.stringify({
          kind: [{ kind: 'write_failed', ...bucket }],
          object: [{ object: 'iceberg.analytics.orders', ...bucket }],
          team: [{ team: 'finance', ...bucket }, { team: 'Unassigned', ...bucket, incidents: 1 }],
          severity: [], status: [], object_level: 'table',
          totals: { incidents: 4, occurrences: 10, open: 3, critical: 1, noise_hidden: showNoise ? 0 : 117, show_noise: showNoise },
        }),
        { status: 200 },
      );
    }
    if (url.includes('/incidents')) {
      const showNoise = url.includes('show_noise=true');
      const items = [row(1), ...(showNoise ? [row(2, { fqn: 'iceberg.accept_s1.t', noise: true, team: 'acceptance-tests' })] : [])];
      return new Response(JSON.stringify({ items, total: items.length, noise_hidden: showNoise ? 0 : 117, show_noise: showNoise }), { status: 200 });
    }
    return new Response('{}', { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('incident filter model', () => {
  it('hides noise by default and only sends show_noise when toggled', () => {
    expect(toParams(DEFAULT_FILTERS)).toEqual({ status: 'active' });
    expect(toParams({ ...DEFAULT_FILTERS, show_noise: '1', team: 'finance', kind: 'run_failed' })).toEqual({
      status: 'active', team: 'finance', kind: 'run_failed', show_noise: 'true',
    });
  });
  it('turns a bucket into a filter patch', () => {
    expect(drillPatch('kind', 'run_failed')).toEqual({ kind: 'run_failed' });
    expect(drillPatch('team', 'finance')).toEqual({ team: 'finance' });
    expect(drillPatch('object', 'iceberg.acme')).toEqual({ fqn: 'iceberg.acme' });
    expect(drillPatch('object', '(no object)')).toEqual({ fqn: '' });
  });
  it('counts active filters and words the noise note', () => {
    expect(activeFilterCount(DEFAULT_FILTERS)).toBe(0);
    expect(activeFilterCount({ ...DEFAULT_FILTERS, kind: 'x', status: 'resolved' })).toBe(2);
    expect(noiseLabel(117, false)).toBe('117 test/synthetic hidden');
    expect(noiseLabel(0, false)).toBe('No test/synthetic incidents');
    expect(noiseLabel(0, true)).toBe('Showing test and synthetic incidents');
  });
});

describe('incidents page at scale', () => {
  it('shows grouped counts, the hidden-noise note and filters by clicking a group', async () => {
    const fetchMock = mockApi();
    renderPage();
    expect(await screen.findByTestId('noise-note')).toHaveTextContent('117 test/synthetic hidden');
    expect(screen.getByLabelText('Incidents by kind')).toHaveTextContent('write_failed');
    expect(screen.getByLabelText('Incidents by kind')).toHaveTextContent('9x');
    const urls = () => fetchMock.mock.calls.map(([u]) => String(u));
    expect(urls().some((u) => u.includes('/incidents?') && !u.includes('show_noise'))).toBe(true);

    await userEvent.click(document.querySelector('[data-group="kind:write_failed"]') as HTMLElement);
    await waitFor(() => expect(urls().some((u) => u.includes('/incidents?') && u.includes('kind=write_failed'))).toBe(true));
  });

  it('the toggle requests noise and marks synthetic rows', async () => {
    const fetchMock = mockApi();
    renderPage();
    await screen.findByTestId('noise-note');
    await userEvent.click(screen.getByLabelText('Show test and synthetic'));
    await waitFor(() => expect(screen.getByTestId('noise-note')).toHaveTextContent('Showing test and synthetic'));
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('show_noise=true'))).toBe(true);
  });

  it('groups by team and exposes team in the filter bar', async () => {
    mockApi();
    renderPage();
    await userEvent.click(await screen.findByRole('tab', { name: 'By team' }));
    expect(screen.getByLabelText('Incidents by team')).toHaveTextContent('Unassigned');
    expect(screen.getByLabelText('Team')).toBeInTheDocument();
  });
});
