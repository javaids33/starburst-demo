import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Checks } from '../Checks';
import { Focus } from '../Focus';
import { Slas } from '../Slas';
import { TablePage } from '../TablePage';
import mod from '../index';
import { breakdown, buildCheckBody, joinFocus, prefillHref, scoreTone } from '../lib';
import { buildTabs } from '../Page';
import type { Avail } from '../Overview';

const ALL: Avail = { health: true, sla: true, checks: true, usage: true, incidents: true, impact: true, subs: true };

function mockApi(routes: Record<string, unknown>, calls: { url: string; method: string; body?: string }[] = []) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? 'GET', body: init?.body as string | undefined });
      const key = Object.keys(routes).find((k) => url.includes(k));
      if (!key) return new Response(JSON.stringify({ detail: 'nope' }), { status: 404 });
      return new Response(JSON.stringify(routes[key]), { status: 200 });
    }),
  );
  return calls;
}
const wrap = (ui: React.ReactNode, path = '/') => (
  <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="*" element={ui} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>
);

describe('reliability_ui lib', () => {
  it('declares module and hides tabs for missing features', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('reliability/*');
    expect(buildTabs(ALL).map((t) => t.id)).toEqual(['overview', 'slas', 'checks', 'focus', 'products']);
    expect(buildTabs({ ...ALL, sla: false, checks: false, usage: false }).map((t) => t.id)).toEqual(['overview']);
    expect(scoreTone(95)).toBe('success');
    expect(prefillHref('checks', 'a.b.c')).toBe('/reliability?tab=checks&add=a.b.c');
  });
  it('builds check bodies per kind and validates', () => {
    const base = { fqn: 'iceberg.demo.t', name: 'n', kind: 'row_count_min' as const, values: {}, sql: '', severity: 'warning', cron: '', trigger_on_write: false };
    expect(buildCheckBody(base).error).toMatch(/Min rows/);
    expect(buildCheckBody({ ...base, values: { min: '5' } }).body).toMatchObject({ params: { min: 5 }, kind: 'row_count_min' });
    expect(buildCheckBody({ ...base, fqn: 'x.y' }).error).toMatch(/catalog/);
    expect(buildCheckBody({ ...base, kind: 'custom_sql', sql: 'select true' }).body).toMatchObject({ sql: 'select true' });
    expect(buildCheckBody({ ...base, kind: 'range', values: { column: 'c' } }).error).toMatch(/min/);
  });
  it('joins usage with sla and checks; breakdown matches weights', () => {
    const rows = joinFocus(
      [{ fqn: 'a.b.c', queries: 5, distinct_users: 1, bytes_read: 0 }, { fqn: 'a.b.d', queries: 2, distinct_users: 1, bytes_read: 0 }],
      [{ fqn: 'a.b.c', state: 'ok', last_updated_at: null, due_at: null, evaluated_at: null, breached_since: null }],
      [{ fqn: 'a.b.c', checks: 2, last_status: 'pass', pass_rate_30d: 1, failing: 0 }],
    );
    expect(rows[0]).toMatchObject({ sla: 'ok', checks: 2, covered: true });
    expect(rows[1]).toMatchObject({ sla: null, checks: 0, covered: false });
    const b = breakdown({ freshness_score: 100, quality_score: 50, reliability_score: 80, details: { weights: { freshness: 0.4, quality: 0.4, reliability: 0.2 } } });
    expect(b.map((r) => r.contribution)).toEqual([40, 20, 16]);
  });
});

describe('reliability_ui components', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('creating an SLA posts the body', async () => {
    const calls = mockApi({ '/freshness_sla/slas': { items: [], total: 0 }, '/freshness_sla/status': { items: [], total: 0 } });
    render(wrap(<Slas prefill="iceberg.demo.t" />));
    const input = (await screen.findByLabelText('SLA table')) as HTMLInputElement;
    expect(input.value).toBe('iceberg.demo.t');
    fireEvent.change(screen.getByLabelText('Max age'), { target: { value: '90' } });
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/freshness_sla/slas'))).toBe(true));
    const post = calls.find((c) => c.method === 'POST')!;
    expect(JSON.parse(post.body!)).toMatchObject({ fqn: 'iceberg.demo.t', kind: 'max_age', max_age_minutes: 90 });
  });

  it('Add check prefills the fqn and creating persists', async () => {
    const calls = mockApi({ '/quality_checks/checks': { items: [], total: 0 } });
    render(wrap(<Checks prefill="iceberg.demo.orders" />));
    const input = (await screen.findByLabelText('Check table')) as HTMLInputElement;
    expect(input.value).toBe('iceberg.demo.orders');
    fireEvent.change(screen.getByLabelText('Min rows'), { target: { value: '10' } });
    fireEvent.click(screen.getByText('Create'));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toMatchObject({ fqn: 'iceberg.demo.orders', kind: 'row_count_min', params: { min: 10 } });
  });

  it('usage focus shows badges and Add actions', async () => {
    mockApi({
      '/usage/tables/top': { items: [{ fqn: 'a.b.c', queries: 9, distinct_users: 2, bytes_read: 0 }, { fqn: 'a.b.d', queries: 3, distinct_users: 1, bytes_read: 0 }], total: 2 },
      '/freshness_sla/status': { items: [{ fqn: 'a.b.c', state: 'ok' }], total: 1 },
      '/freshness_sla/slas': { items: [], total: 0 },
      '/quality_checks/summary': { items: [{ fqn: 'a.b.c', checks: 2, failing: 0 }], total: 1 },
    });
    render(wrap(<Focus slaOn checksOn />));
    expect(await screen.findByText('a.b.c')).toBeTruthy();
    expect(screen.getByText('Add SLA')).toBeTruthy();
    expect(screen.getByText('Add check')).toBeTruthy();
  });

  it('shows an error state on API failure', async () => {
    mockApi({});
    render(wrap(<Focus slaOn={false} checksOn={false} />));
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
  });

  it('table page renders gauge, breakdown and impact with Subscribe', async () => {
    mockApi({
      '/health_score/tables/': { fqn: 'a.b.c', score: 82, freshness_score: 100, quality_score: 70, reliability_score: 60, usage_weight: 1, flags: ['no_checks'], computed_at: 'x', details: { weights: { freshness: 0.4, quality: 0.4, reliability: 0.2 } } },
      '/freshness_sla/status': { items: [{ fqn: 'a.b.c', state: 'at_risk', last_updated_at: null, due_at: null }], total: 1 },
      '/freshness_sla/breaches': { items: [], total: 0 },
      '/quality_checks/checks': { items: [{ id: 1, fqn: 'a.b.c', name: 'rows', kind: 'row_count_min' }], total: 1 },
      '/impact_analysis/': { root: 'a.b.c', downstream: [{ fqn: 'a.b.v', kind: 'view', distance: 1, owner: null, team: null, queries_7d: 3, last_read: null }], consumers: [], owners: [] },
    });
    render(wrap(<TablePage fqn="a.b.c" on={ALL} />));
    expect(await screen.findByTestId('gauge')).toHaveTextContent('82');
    expect(within(screen.getByTestId('breakdown')).getAllByRole('row').length).toBe(4);
    expect(screen.getByTestId('breakdown')).toHaveTextContent('40');
    expect(screen.getByText('Subscribe')).toBeTruthy();
    expect(await screen.findByText('a.b.v')).toBeTruthy();
  });
});

import { filterImpact, incidentTable, matchesScope } from '../lib';

describe('reliability helpers (review fixes)', () => {
  it('incidentTable falls back to job target', () => {
    expect(incidentTable({ fqn: 'a.b.c' })).toBe('a.b.c');
    expect(incidentTable({ fqn: null, title: 'job mv.iceberg.s.m failed' })).toBe('iceberg.s.m');
    expect(incidentTable({ fqn: null, detail: { outputs: ['x.y.z'] } })).toBe('x.y.z');
  });
  it('filterImpact hides console clients and physical versions', () => {
    const r = filterImpact([{ fqn: 'a.b.t__v2' }, { fqn: 'a.b.t' }], [{ name: 'console-ui/rid:1' }, { name: 'superset' }]);
    expect(r.downstream.map((d) => d.fqn)).toEqual(['a.b.t']);
    expect(r.consumers.map((c) => c.name)).toEqual(['superset']);
  });
  it('matchesScope is a case-insensitive substring', () => {
    expect(matchesScope('iceberg.Acme.t', 'acme')).toBe(true);
    expect(matchesScope(null, 'acme')).toBe(false);
    expect(matchesScope(null, '')).toBe(true);
  });
});
