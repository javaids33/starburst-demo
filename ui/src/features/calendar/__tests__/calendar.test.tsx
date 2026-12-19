import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import mod from '../index';
import Page, { Chips } from '../Page';
import { bucket, rollingWeek, daysOf, describeInterval, rangeFor, zonedToUtc, type Occurrence } from '../lib';

const occ = (start: string, state: Occurrence['state'] = 'planned', name = 'j'): Occurrence => ({
  schedule_id: name, name, target_type: 'job', start, end: start, state,
});

describe('calendar lib', () => {
  it('exports a Workflows module', () => {
    expect(mod.id).toBe('calendar');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/calendar');
  });

  it('computes timezone-correct ranges across DST', () => {
    const tz = 'America/New_York';
    // 2025-03-09 is spring forward: the local day is 23h
    const r = rangeFor('day', Date.parse('2025-03-09T18:00:00Z'), tz);
    expect((r.to - r.from) / 3600_000).toBe(23);
    expect(new Date(r.from).toISOString()).toBe('2025-03-09T05:00:00.000Z');
    const w = rangeFor('week', Date.parse('2025-03-12T12:00:00Z'), tz);
    expect(daysOf(w, tz)).toHaveLength(7);
    const m = rangeFor('month', Date.parse('2025-03-12T12:00:00Z'), tz);
    expect(daysOf(m, tz).length % 7).toBe(0);
    expect(zonedToUtc(2025, 6, 1, tz)).toBe(Date.parse('2025-07-01T04:00:00Z'));
  });

  it('buckets by hour and marks conflicts', () => {
    const items = [occ('2025-01-10T03:00:00Z'), occ('2025-01-10T03:05:00Z', 'failed', 'k'), occ('2025-01-10T04:00:00Z')];
    const cells = bucket(items, [{ start: '2025-01-10T03:00:00Z', end: '2025-01-10T03:10:00Z', concurrency: 3, schedule_ids: [], names: [] }], 'UTC', 'hour');
    expect(cells.get('2025-1-10T3')?.items).toHaveLength(2);
    expect(cells.get('2025-1-10T3')?.conflict).toBe(3);
    expect(cells.get('2025-1-10T4')?.conflict).toBe(0);
  });

  it('describes intervals', () => {
    expect(describeInterval(3600)).toBe('every hour');
    expect(describeInterval(900)).toBe('every 15 min');
  });
});

describe('rolling week and collapsed items', () => {
  it('rolling week starts today and spans 7 days', () => {
    const r = rollingWeek(Date.parse('2026-12-19T15:00:00Z'), 'UTC');
    expect(new Date(r.from).toISOString()).toBe('2026-12-19T00:00:00.000Z');
    expect(new Date(r.to).toISOString()).toBe('2026-12-26T00:00:00.000Z');
  });
});

describe('Chips', () => {
  it('renders server-collapsed per-hour summaries as counts', () => {
    const item = { ...occ('2025-01-10T03:00:00Z', 'succeeded', 'mv'), count: 60, collapsed: true };
    render(<Chips cell={{ key: 'k', items: [item], conflict: 0 }} tz="UTC" />);
    expect(screen.getByText('60 succeeded')).toBeInTheDocument();
  });
  it('collapses more than 20 per hour into counts', () => {
    const items = Array.from({ length: 25 }, (_, i) => occ('2025-01-10T03:00:00Z', i < 5 ? 'failed' : 'succeeded', `n${i}`));
    render(<Chips cell={{ key: 'k', items, conflict: 0 }} tz="UTC" />);
    expect(screen.getByText('5 failed')).toBeInTheDocument();
    expect(screen.getByText('20 succeeded')).toBeInTheDocument();
    expect(screen.queryByText(/n3/)).toBeNull();
  });
  it('shows individual chips when few', () => {
    render(<Chips cell={{ key: 'k', items: [occ('2025-01-10T03:00:00Z', 'planned', 'nightly')], conflict: 0 }} tz="UTC" />);
    expect(screen.getByText(/nightly/)).toBeInTheDocument();
  });
});

describe('Calendar page', () => {
  it('renders occurrences, up next and detected list', async () => {
    const now = new Date();
    const start = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 12)).toISOString();
    const body = (url: string) => {
      if (url.includes('/features')) return [{ id: 'jobs', title: 'Jobs', status: 'ok' }];
      if (url.includes('/occurrences')) return { items: [{ ...occ(start, 'succeeded', 'nightly') }], total: 1 };
      if (url.includes('/conflicts')) return { items: [], total: 0 };
      if (url.includes('/next')) return { items: [occ(start, 'planned', 'upnext')], total: 1 };
      if (url.includes('/detected')) {
        return { items: [{ fingerprint: 'f', interval_s: 3600, suggested_cron: '7 * * * *', sample_sql: 'select 1', user: 'alice' }], total: 1 };
      }
      return {};
    };
    vi.stubGlobal('fetch', vi.fn(async (u: string) => new Response(JSON.stringify(body(String(u))), { status: 200 })));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <Page />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText('upnext')).toBeInTheDocument());
    expect(screen.getByText('every hour')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('link', { name: 'Make a job' })).toBeInTheDocument());
    vi.unstubAllGlobals();
  });
});
