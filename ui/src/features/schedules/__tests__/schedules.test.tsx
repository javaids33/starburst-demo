import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { vi } from 'vitest';
import mod from '../index';
import { emptyForm, toBody, validateForm } from '../types';
import { ScheduleFormModal } from '../ScheduleFormModal';
import Page, { formatNextRun } from '../Page';

describe('schedules feature', () => {
  it('exports a Workflows module', () => {
    expect(mod.id).toBe('schedules');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/schedules');
  });

  it('validates the form', () => {
    const f = { ...emptyForm('job'), target_id: '7' };
    expect(validateForm(f)).toBeNull();
    expect(validateForm({ ...f, target_id: ' ' })).toMatch(/Target id/);
    expect(validateForm({ ...f, cron: '* * *' })).toMatch(/5 fields/);
    expect(validateForm({ ...f, params: '[1]' })).toMatch(/object/);
    expect(validateForm({ ...f, params: '{' })).toMatch(/JSON/);
    expect(toBody({ ...f, params: '{"a":1}', name: ' ' })).toMatchObject({ params: { a: 1 }, name: undefined, target_id: '7' });
  });

  it('renders the form with target types from /targets', () => {
    render(
      <ScheduleFormModal open editing={false} targets={[{ type: 'job', label: 'Job' }, { type: 'dag', label: 'DAG' }]} onClose={() => {}} onSubmit={() => {}} />,
    );
    expect(screen.getByRole('option', { name: 'DAG' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled();
  });

  it('formats the next run in the schedule timezone', () => {
    expect(formatNextRun('2026-12-20T06:00:00Z', 'UTC')).toMatch(/20 Dec 2026.*06:00.*UTC/);
    expect(formatNextRun('2026-12-20T06:00:00Z', 'Bogus/Zone')).toBe('2026-12-20T06:00:00.000Z');
  });

  it('lists schedules', async () => {
    const body = (url: string) =>
      url.includes('/targets')
        ? { items: [{ type: 'job', label: 'Job' }], total: 1 }
        : {
            items: [{ id: 'a', name: 'nightly', target_type: 'job', target_id: '7', target_name: 'load', params: {}, cron: '0 3 * * *', timezone: 'UTC',
              enabled: true, misfire_policy: 'skip', max_concurrent: 1, failure_limit: 5, consecutive_failures: 0, next_run_at: null,
              last_run_at: null, owner: 'me', est_duration_s: null, last_state: 'succeeded' }],
            total: 1,
          };
    vi.stubGlobal('fetch', vi.fn(async (u: string) => new Response(JSON.stringify(body(String(u))), { status: 200 })));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <Page />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText('nightly')).toBeInTheDocument());
    expect(screen.getByText('job: load')).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
