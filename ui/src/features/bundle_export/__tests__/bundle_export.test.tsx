import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import { ToastHost, _resetToasts } from '../../../shell/components';
import Page from '../Page';
import { buildRequest } from '../model';
import mod from '../index';

const result = {
  id: 'abc',
  files: [
    { path: 'ddl/iceberg/demo/t.sql', sha256: 'a'.repeat(64), size: 120 },
    { path: 'schemas/iceberg/demo.sql', sha256: 'b'.repeat(64), size: 40 },
  ],
  required_secrets: ['svc.token'],
  sha256: 'c'.repeat(64),
  size: 2048,
  signed: true,
  created_at: '2025-01-01T00:00:00Z',
  source_env: 'dev',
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

afterEach(() => _resetToasts());

describe('bundle_export', () => {
  it('module registers under Admin at admin/promotion', () => {
    expect(mod.id).toBe('bundle_export');
    expect(mod.section).toBe('Admin');
    expect(mod.path).toBe('admin/promotion');
  });

  it('buildRequest drops implied schemas and means "all providers" as []', () => {
    const r = buildRequest(new Set(['iceberg']), new Set(['iceberg.a', 'hive.b']), new Set(['ddl', 'schemas']), ['ddl', 'schemas']);
    expect(r).toEqual({ catalogs: ['iceberg'], schemas: ['hive.b'], providers: [] });
    expect(buildRequest(new Set(), new Set(['a.b']), new Set(['ddl']), ['ddl', 'schemas']).providers).toEqual(['ddl']);
  });

  it('selects, exports, lists secrets and previews a file', async () => {
    const fetchMock = mockFetch({
      '/api/v1/bundle_export/providers': { items: [{ id: 'schemas', order: 20 }, { id: 'ddl', order: 30 }], total: 2, signing: true },
      '/api/v1/bundle_export/catalogs/iceberg/schemas': { items: [{ name: 'demo' }], total: 1 },
      '/api/v1/bundle_export/catalogs': { items: [{ name: 'iceberg' }], total: 1 },
      '/api/v1/bundle_export/exports/abc/file': { path: 'ddl/iceberg/demo/t.sql', size: 120, truncated: false, content: 'CREATE TABLE x;' },
      '/api/v1/bundle_export/exports': (init?: RequestInit) =>
        init?.method === 'POST' ? result : { items: [], total: 0 },
    });
    renderPage();
    const exportBtn = await screen.findByRole('button', { name: 'Export bundle' });
    expect(exportBtn).toBeDisabled();
    fireEvent.click(await screen.findByLabelText('Schemas of iceberg'));
    fireEvent.click(await screen.findByLabelText('schema iceberg.demo'));
    await waitFor(() => expect(exportBtn).toBeEnabled());
    fireEvent.click(exportBtn);
    expect(await screen.findByText('2 files')).toBeInTheDocument();
    expect(screen.getByText('svc.token')).toBeInTheDocument();
    expect(screen.getAllByText('signed').length).toBeGreaterThan(0);
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ catalogs: [], schemas: ['iceberg.demo'], providers: [] });
    fireEvent.click(screen.getByText('ddl/iceberg/demo/t.sql'));
    expect(await screen.findByText(/CREATE TABLE x;/)).toBeInTheDocument();
  });

  it('shows an error toast when the export fails', async () => {
    mockFetch({
      '/api/v1/bundle_export/providers': { items: [{ id: 'ddl', order: 30 }], total: 1, signing: false },
      '/api/v1/bundle_export/catalogs': { items: [{ name: 'iceberg' }], total: 1 },
      '/api/v1/bundle_export/exports': (init?: RequestInit) =>
        init?.method === 'POST' ? new Response(JSON.stringify({ detail: 'provider ddl failed: boom' }), { status: 422 }) : { items: [], total: 0 },
    });
    renderPage();
    fireEvent.click(await screen.findByLabelText('catalog iceberg'));
    fireEvent.click(screen.getByRole('button', { name: 'Export bundle' }));
    expect(await screen.findByText(/provider ddl failed: boom/)).toBeInTheDocument();
  });

  it('subtitle does not claim signing when the API has no key', async () => {
    mockFetch({
      '/api/v1/bundle_export/providers': { items: [{ id: 'ddl', order: 30 }], total: 1, signing: false },
      '/api/v1/bundle_export/catalogs': { items: [], total: 0 },
      '/api/v1/bundle_export/exports': { items: [], total: 0 },
    });
    renderPage();
    expect(await screen.findByText(/unsigned until CONSOLE_BUNDLE_KEY/)).toBeInTheDocument();
  });
});
