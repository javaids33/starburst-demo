import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mockFetch } from '../../../test/helpers';
import { ToastHost, _resetToasts } from '../../../shell/components';
import Page from '../Page';
import mod from '../index';
import { buildRequest, checklistMarkdown, parseList, type Checklist } from '../model';

vi.mock('../../../shell/components', async (orig) => {
  const actual = await orig<typeof import('../../../shell/components')>();
  return {
    ...actual,
    SqlDiff: (p: { original: string; modified: string }) => (
      <div data-testid="sqldiff">
        {p.original}|{p.modified}
      </div>
    ),
  };
});

const exportsList = {
  items: [
    { id: 'e1', created_at: '2026-01-02T03:04:05Z', sha256: 'a'.repeat(64), size: 10, signed: true, actor: 'admin' },
    { id: 'e2', created_at: '2026-01-01T03:04:05Z', sha256: 'b'.repeat(64), size: 10, signed: false, actor: 'admin' },
  ],
  total: 2,
};

const diffResult = {
  left: 'e1',
  right: 'live:dev',
  summary: { added: 1, removed: 0, changed: 1, unchanged: 3 },
  files: [
    {
      path: 'ddl/iceberg/demo/v.sql',
      provider: 'ddl',
      status: 'changed',
      left_size: 30,
      right_size: 40,
      diff: '-SELECT id\n+SELECT id, name\n',
      left: 'CREATE VIEW v AS SELECT id',
      right: 'CREATE VIEW v AS SELECT id, name',
      truncated: false,
    },
    {
      path: 'schemas/iceberg/new.sql',
      provider: 'schemas',
      status: 'added',
      left_size: null,
      right_size: 20,
      diff: '+CREATE SCHEMA new\n',
      left: null,
      right: 'CREATE SCHEMA new',
      truncated: false,
    },
  ],
};

const checklist: Checklist = {
  export_id: 'e1',
  source_env: 'dev',
  created_at: '2026-01-02T03:04:05Z',
  trino_version: '484',
  signed: true,
  total_items: 3,
  items: [
    { provider: 'ddl', files: 2 },
    { provider: 'business_logic', files: 1 },
  ],
  required_secrets: ['svc.token'],
  secrets: [{ ref: 'svc.token', scope: 'svc', key: 'token', files: ['business_logic/rules.json'], in_manifest: true }],
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ToastHost />
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  _resetToasts();
  vi.unstubAllGlobals();
});

describe('bundle_tools', () => {
  it('registers a Promotion child under Admin at admin/promotion/diff', () => {
    expect(mod.id).toBe('bundle_tools');
    expect(mod.section).toBe('Admin');
    expect(mod.parent).toBe('bundle_export');
    expect(mod.path).toBe('admin/promotion/diff');
  });

  it('parseList trims, drops blanks and dedupes', () => {
    expect(parseList(' ddl, schemas\nddl ,, ')).toEqual(['ddl', 'schemas']);
    expect(parseList('  ')).toEqual([]);
  });

  it('buildRequest needs an export id for a stored side and maps the live side to a live selection', () => {
    expect(buildRequest({ kind: 'export', exportId: '' }, { kind: 'live', providers: [], schemas: [] })).toBeNull();
    expect(
      buildRequest({ kind: 'export', exportId: 'e1' }, { kind: 'live', providers: ['ddl'], schemas: ['iceberg.demo'] }),
    ).toEqual({
      left: { export_id: 'e1' },
      right: { live: { catalogs: [], schemas: ['iceberg.demo'], providers: ['ddl'] } },
    });
  });

  it('checklistMarkdown lists every item and every secret ref', () => {
    const md = checklistMarkdown(checklist);
    expect(md).toContain('- [ ] ddl: 2 file(s)');
    expect(md).toContain('- [ ] svc.token (used by business_logic/rules.json)');
    expect(md).toContain('never shipped in the bundle');
  });

  it('compares a stored export with the live side, shows change badges and the SQL diff', async () => {
    const fetchMock = mockFetch({
      '/api/v1/features': [{ id: 'bundle_export', title: 'Promotion', status: 'ok' }],
      '/api/v1/bundle_export/exports': exportsList,
      '/api/v1/bundle_tools/diff': (init?: RequestInit) => (init?.method === 'POST' ? diffResult : {}),
    });
    renderPage();
    const leftExport = await screen.findByLabelText('left export');
    await waitFor(() => expect(within(leftExport as HTMLElement).getAllByRole('option').length).toBeGreaterThan(1));
    fireEvent.change(leftExport, { target: { value: 'e1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }));

    const summary = await screen.findByTestId('diff-summary');
    expect(summary).toHaveTextContent('1 added');
    expect(summary).toHaveTextContent('3 unchanged');
    expect((await screen.findAllByText('ddl/iceberg/demo/v.sql')).length).toBeGreaterThan(0);
    expect(screen.getByText('changed', { selector: '.bt-badge' })).toBeInTheDocument();
    expect(await screen.findByTestId('sqldiff')).toHaveTextContent('CREATE VIEW v AS SELECT id|CREATE VIEW v AS SELECT id, name');

    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      left: { export_id: 'e1' },
      right: { live: { catalogs: [], schemas: [], providers: [] } },
    });
  });

  it('shows the checklist with every secret and downloads it as markdown', async () => {
    mockFetch({
      '/api/v1/features': [{ id: 'bundle_export', title: 'Promotion', status: 'ok' }],
      '/api/v1/bundle_export/exports': exportsList,
      '/api/v1/bundle_tools/checklist/e1': checklist,
    });
    const createObjectURL = vi.fn(() => 'blob:x');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderPage();
    fireEvent.click(await screen.findByText('Checklist'));
    const secrets = await screen.findByLabelText('required secrets');
    expect(within(secrets).getByText('svc.token')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Download checklist' }));
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
  });

  it('says so when the promotion export feature is not installed', async () => {
    mockFetch({ '/api/v1/features': [] });
    renderPage();
    expect(await screen.findByText('Promotion export is not installed')).toBeInTheDocument();
  });
});
