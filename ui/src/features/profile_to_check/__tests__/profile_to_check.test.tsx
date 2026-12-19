import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';
import { buildAssertion, hourOf, presetCron } from '../api';

const preview = {
  fingerprint: 'fp1',
  owner: 'alice',
  fqn: 'iceberg.sales.orders',
  sample_sql: 'SELECT order_id FROM iceberg.sales.orders',
  query_type: 'SELECT',
  suggested_cron: '0 8 * * *',
};

function mockFetch(posted: unknown[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (u: string, init?: RequestInit) => {
      const url = String(u);
      let body: unknown = { items: [], total: 0 };
      if (url.includes('/features')) body = [{ id: 'profile_to_check', title: 'x', status: 'ok' }];
      else if (url.includes('from-fingerprint') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        body = { check_id: 7, schedule_id: 's1', fqn: preview.fqn, name: 'profile:fp1', kind: 'custom_sql', cron: '0 8 * * *', owner: 'alice', subscription_id: null, warnings: [] };
      } else if (url.includes('from-fingerprint')) body = preview;
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}

const wrap = (path: string) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[path]}>
      <Page />
    </MemoryRouter>
  </QueryClientProvider>
);

afterEach(() => vi.unstubAllGlobals());

describe('profile_to_check', () => {
  it('declares a hidden Query route', () => {
    expect(mod.section).toBe('Query');
    expect(mod.path).toBe('checks/from-query');
    expect(mod.hidden).toBe(true);
  });

  it('pre-fills the suggested daily cron and creates the check in one click', async () => {
    const posted: unknown[] = [];
    mockFetch(posted);
    render(wrap('/checks/from-query?fingerprint=fp1'));
    expect(await screen.findByText(/Owner alice/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Daily at 08:00' }).getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Create check' }));
    await waitFor(() => expect(posted.length).toBe(1));
    expect(posted[0]).toEqual({ fingerprint: 'fp1', cron: '0 8 * * *', assertion: { type: 'non_empty' } });
    expect(await screen.findByText(/Scheduled/)).toBeTruthy();
  });

  it('blocks creation until a row-count assertion has a bound', async () => {
    mockFetch([]);
    render(wrap('/checks/from-query?fingerprint=fp1'));
    await screen.findByText(/Owner alice/);
    fireEvent.change(screen.getByLabelText('Assertion'), { target: { value: 'row_count_between' } });
    expect(screen.getByRole('button', { name: 'Create check' }).hasAttribute('disabled')).toBe(true);
    fireEvent.change(screen.getByLabelText('Min'), { target: { value: '5' } });
    expect(screen.getByRole('button', { name: 'Create check' }).hasAttribute('disabled')).toBe(false);
  });

  it('switches to a weekly preset with the chosen day', async () => {
    const posted: unknown[] = [];
    mockFetch(posted);
    render(wrap('/checks/from-query?fingerprint=fp1'));
    await screen.findByText(/Owner alice/);
    fireEvent.click(screen.getByRole('button', { name: 'Weekly' }));
    fireEvent.change(screen.getByLabelText('Day of week'), { target: { value: '5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create check' }));
    await waitFor(() => expect(posted.length).toBe(1));
    expect((posted[0] as { cron: string }).cron).toBe('0 8 * * 5');
  });
});

describe('helpers', () => {
  it('derives hour and cron presets', () => {
    expect(hourOf('0 8 * * *')).toBe(8);
    expect(hourOf(undefined)).toBe(8);
    expect(presetCron('hourly', 8, 1)).toBe('0 * * * *');
    expect(presetCron('weekly', 6, 0)).toBe('0 6 * * 0');
  });

  it('builds assertions and reports picker errors', () => {
    expect(buildAssertion('non_empty', '', '')).toEqual({ assertion: { type: 'non_empty' } });
    expect(buildAssertion('row_count_between', '1', '9').assertion).toEqual({ type: 'row_count_between', min: 1, max: 9 });
    expect(buildAssertion('row_count_between', '', '').error).toBeTruthy();
    expect(buildAssertion('row_count_between', '9', '1').error).toBeTruthy();
    expect(buildAssertion('scalar_threshold', '1', '2').error).toBeTruthy();
    expect(buildAssertion('scalar_threshold', '', '3').assertion).toEqual({ type: 'scalar_threshold', max: 3 });
  });
});
