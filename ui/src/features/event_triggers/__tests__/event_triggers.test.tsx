import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { vi } from 'vitest';
import mod from '../index';
import { emptyForm, toBody, validateForm } from '../types';
import { TriggerFormModal } from '../TriggerFormModal';
import Page from '../Page';

describe('event_triggers feature', () => {
  it('exports a Workflows module', () => {
    expect(mod.id).toBe('event_triggers');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/triggers');
  });

  it('validates the form', () => {
    const f = { ...emptyForm('job'), target_id: '7', watch_fqn: 'iceberg.demo.orders' };
    expect(validateForm(f)).toBeNull();
    expect(validateForm({ ...f, target_id: ' ' })).toMatch(/Target id/);
    expect(validateForm({ ...f, watch_fqn: 'a.b' })).toMatch(/catalog.schema.table/);
    expect(toBody({ ...f, target_id: ' 7 ' })).toMatchObject({ target_id: '7', debounce_s: 60 });
  });

  it('renders the form with target types', () => {
    render(<TriggerFormModal open targets={[{ type: 'job', label: 'Job' }, { type: 'dag', label: 'DAG' }]} onClose={() => {}} onSubmit={() => {}} />);
    expect(screen.getByRole('option', { name: 'DAG' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled();
  });

  it('lists triggers', async () => {
    const body = (url: string) =>
      url.includes('/targets')
        ? { items: [{ type: 'job', label: 'Job' }], total: 1 }
        : {
            items: [{ id: 'a', target_type: 'job', target_id: '7', watch_fqn: 'iceberg.demo.orders', debounce_s: 60, last_snapshot_id: 1,
              pending_since: null, enabled: true, owner: 'me', last_fired_at: null, last_run_id: null, last_error: null, created_at: '2030-01-01T00:00:00Z' }],
            total: 1,
          };
    vi.stubGlobal('fetch', vi.fn(async (u: string) => new Response(JSON.stringify(body(String(u))), { status: 200 })));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <Page />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText('iceberg.demo.orders')).toBeInTheDocument());
    expect(screen.getByText('job: 7')).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
