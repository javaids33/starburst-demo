import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import TemplatesPage from './TemplatesPage';
import mod from './index';
import { identifierError, initialValues, missingRequired, toParams, validJobName } from './form';
import type { Template, TemplateParam } from './api';

type Call = { method: string; path: string; body: unknown };
const calls: Call[] = [];

const maintenance: Template = {
  id: 'iceberg_maintenance',
  name: 'Iceberg maintenance',
  description: 'Compact small files and expire old snapshots.',
  kind: 'job',
  parameters: [
    { name: 'table', type: 'table', required: true },
    { name: 'retention', type: 'string', default: '7d', required: false },
  ],
  statements: [
    { kind: 'sql', sql: 'ALTER TABLE ${table} EXECUTE optimize' },
    { kind: 'sql', sql: 'ALTER TABLE ${table} EXECUTE expire_snapshots(retention_threshold => ${retention})' },
  ],
  version: 1,
  created_by: 'console',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
};
const others: Template[] = ['daily_snapshot', 'ctas_aggregate', 'dedupe_latest_per_key', 'incremental_watermark_load'].map(
  (id) => ({
    ...maintenance,
    id,
    name: id.replace(/_/g, ' '),
    description: `Other template ${id}.`,
    parameters: [],
    statements: [{ kind: 'sql', sql: 'SELECT 1' }],
  }),
);
const templates = [maintenance, ...others];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

let listStatus = 200;

beforeEach(() => {
  calls.length = 0;
  listStatus = 200;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = new URL(String(input), 'http://localhost');
      const method = (init?.method ?? 'GET').toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, path: u.pathname + u.search, body });
      if (method === 'GET' && u.pathname === '/api/v1/workflow_templates/templates') {
        if (listStatus !== 200) return json({ detail: 'not found' }, listStatus);
        const q = u.searchParams.get('q');
        const items = q ? templates.filter((t) => t.name.toLowerCase().includes(q.toLowerCase())) : templates;
        return json({ items, total: items.length });
      }
      if (method === 'POST' && u.pathname === '/api/v1/workflow_templates/templates/iceberg_maintenance/preview') {
        const table = body.params?.table;
        if (table === 'iceberg.scratch.missing') return json({ detail: 'table iceberg.scratch.missing does not exist' }, 422);
        return json({
          template_id: 'iceberg_maintenance',
          params: body.params,
          statements: [
            { kind: 'sql', sql: `ALTER TABLE ${table} EXECUTE optimize` },
            { kind: 'sql', sql: `ALTER TABLE ${table} EXECUTE expire_snapshots(retention_threshold => '7d')` },
          ],
          sql: `ALTER TABLE ${table} EXECUTE optimize;\n\nALTER TABLE ${table} EXECUTE expire_snapshots(retention_threshold => '7d');`,
        });
      }
      if (method === 'POST' && u.pathname === '/api/v1/workflow_templates/templates/iceberg_maintenance/instantiate') {
        return json(
          { id: 'j9', job_id: 'j9', name: body.name, template_id: 'iceberg_maintenance', template_version: 1, params: body.params },
          201,
        );
      }
      return json({ detail: 'not found' }, 404);
    }),
  );
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/workflows/templates']}>
        <TemplatesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('workflow_templates module', () => {
  it('registers in the Workflows section at workflows/templates', () => {
    expect(mod.id).toBe('workflow_templates');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/templates');
  });
});

describe('form helpers', () => {
  const params: TemplateParam[] = [
    { name: 'table', type: 'table', required: true },
    { name: 'retention', type: 'string', default: '7d', required: false },
    { name: 'n', type: 'int', required: true },
  ];

  it('validates identifiers and table shape', () => {
    expect(identifierError('table', 'iceberg.scratch.orders')).toBeNull();
    expect(identifierError('table', 'scratch.orders')).toMatch(/catalog\.schema\.table/);
    expect(identifierError('identifier', 'a.b.c.d')).toMatch(/at most three/);
    expect(identifierError('identifier', 'a"b')).toMatch(/plain identifiers/);
    expect(identifierError('table', 'a.b.c;drop')).toMatch(/plain identifiers/);
    expect(identifierError('string', 'anything goes')).toBeNull();
  });

  it('fills defaults, reports missing required values and drops blanks', () => {
    const values = initialValues(params);
    expect(values.retention).toBe('7d');
    expect(missingRequired(params, values)).toEqual(['table', 'n']);
    const filled = { ...values, table: 'iceberg.scratch.orders', n: '4', retention: '' };
    expect(missingRequired(params, filled)).toEqual([]);
    expect(toParams(params, filled)).toEqual({ table: 'iceberg.scratch.orders', n: 4 });
  });

  it('checks job names like the jobs API', () => {
    expect(validJobName('orders_maint')).toBe(true);
    expect(validJobName('bad name')).toBe(false);
    expect(validJobName('x'.repeat(129))).toBe(false);
  });
});

describe('TemplatesPage', () => {
  it('shows the gallery cards from the API', async () => {
    renderPage();
    expect(await screen.findByLabelText('Iceberg maintenance')).toBeInTheDocument();
    expect(screen.getByText('Compact small files and expire old snapshots.')).toBeInTheDocument();
    expect(screen.getByText(/2 parameters/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Use daily snapshot' })).toBeInTheDocument();
  });

  it('shows not-installed when the feature is missing', async () => {
    listStatus = 404;
    renderPage();
    expect(await screen.findByText('Workflow templates are not installed')).toBeInTheDocument();
  });

  it('searches via the q parameter', async () => {
    renderPage();
    await screen.findByLabelText('Iceberg maintenance');
    fireEvent.change(screen.getByLabelText('Search templates'), { target: { value: 'snapshot' } });
    await waitFor(() => expect(calls.some((c) => c.path.includes('q=snapshot'))).toBe(true));
    expect(await screen.findByLabelText('daily snapshot')).toBeInTheDocument();
  });

  it('generates a form, previews SQL live and creates the job', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Use Iceberg maintenance' }));
    const dialog = await screen.findByRole('dialog');
    const create = within(dialog).getByRole('button', { name: 'Create job' });
    expect(create).toBeDisabled();

    fireEvent.change(within(dialog).getByLabelText('table'), { target: { value: 'iceberg.scratch.orders' } });
    fireEvent.change(within(dialog).getByLabelText('Job name'), { target: { value: 'orders_maint' } });

    const preview = await within(dialog).findByLabelText('SQL preview');
    await waitFor(() => expect(preview).toHaveTextContent('ALTER TABLE iceberg.scratch.orders EXECUTE optimize'));
    expect(preview).toHaveTextContent("retention_threshold => '7d'");
    const previewCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/preview'));
    // prefilled defaults are sent explicitly, so the pinned job matches what the user saw
    expect(previewCall?.body).toEqual({ params: { table: 'iceberg.scratch.orders', retention: '7d' } });

    await waitFor(() => expect(create).toBeEnabled());
    fireEvent.click(create);
    await waitFor(() => {
      const inst = calls.find((c) => c.path.endsWith('/instantiate'));
      expect(inst?.body).toEqual({
        name: 'orders_maint',
        team: null,
        params: { table: 'iceberg.scratch.orders', retention: '7d' },
      });
    });
  });

  it('shows a server validation error from preview and keeps create disabled', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Use Iceberg maintenance' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('table'), { target: { value: 'iceberg.scratch.missing' } });
    fireEvent.change(within(dialog).getByLabelText('Job name'), { target: { value: 'm1' } });
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('does not exist');
    expect(within(dialog).getByRole('button', { name: 'Create job' })).toBeDisabled();
  });

  it('flags malformed identifiers without calling preview', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Use Iceberg maintenance' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('table'), { target: { value: 'iceberg.scratch."orders"' } });
    expect(within(dialog).getByText(/plain identifiers only/)).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 350));
    expect(calls.some((c) => c.path.endsWith('/preview'))).toBe(false);
  });
});
