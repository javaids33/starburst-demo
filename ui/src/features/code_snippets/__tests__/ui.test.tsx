import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getEditorActions } from '../../../shell/extensions';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import CodeSnippetsPage from '../Page';
import { SnippetsPanel, connFromTrinoUrl } from '../CodeSnippets';

const settings = { env: 'dev', public_trino_url: 'http://localhost:8080', auth_mode: 'header' };

function wrap(ui: ReactNode, at = '/') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mockFetch({ '/api/v1/settings/public': settings });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('module registration', () => {
  it('is a hidden query sub-page nested under the editor', () => {
    expect(mod.id).toBe('code_snippets');
    expect(mod.section).toBe('Query');
    expect(mod.path).toBe('query/snippets');
    expect(mod.parent).toBe('query_editor');
    expect(mod.hidden).toBe(true);
  });

  it('registers the Get code editor action on import', () => {
    const a = getEditorActions().find((x) => x.id === 'code_snippets.get');
    expect(a?.label).toBe('Get code');
  });
});

describe('Get code modal', () => {
  it('opens prefilled from the editor SQL, copies and closes/reopens', async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });

    const sql = 'SELECT 42 FROM demo.trips';
    let node: ReactNode = null;
    const action = getEditorActions().find((x) => x.id === 'code_snippets.get')!;
    await action.run({
      sql,
      selection: '',
      catalog: 'iceberg',
      schema: 'demo',
      setMarkers: () => {},
      openPanel: (_t, n) => {
        node = n;
      },
      insertText: () => {},
    });
    render(wrap(node));

    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    const code = screen.getByLabelText('trino_query.py code');
    expect(code.textContent).toContain('sql = """\nSELECT 42 FROM demo.trips\n"""');
    expect(code.textContent).toContain('schema="demo"');

    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(code.textContent));

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('SnippetsPanel reads the Trino host from settings and asks for SQL when empty', async () => {
    render(wrap(<SnippetsPanel sql="" catalog="" schema="" />));
    expect(await screen.findByText('Write a query first, then choose Get code.')).toBeInTheDocument();
  });
});

describe('code snippets page', () => {
  it('prefills the SQL box from the query string', async () => {
    render(wrap(<CodeSnippetsPage />, '/query/snippets?sql=SELECT%201&catalog=iceberg&schema=demo'));
    const box = (await screen.findByLabelText('SQL')) as HTMLTextAreaElement;
    expect(box.value).toBe('SELECT 1');
    expect(await screen.findByLabelText('trino_query.py code')).toBeInTheDocument();
  });
});

describe('connFromTrinoUrl', () => {
  it('maps host, port and scheme and falls back to the local stack', () => {
    expect(connFromTrinoUrl('https://trino.example.com', 'ann', 'c', 's')).toMatchObject({ host: 'trino.example.com', port: 443, scheme: 'https' });
    expect(connFromTrinoUrl('http://localhost:8080', 'ann', 'c', 's')).toMatchObject({ host: 'localhost', port: 8080, scheme: 'http' });
    expect(connFromTrinoUrl(undefined, 'ann', '', '')).toMatchObject({ host: 'localhost', port: 8080, scheme: 'http' });
    expect(connFromTrinoUrl('not a url', 'ann', '', '')).toMatchObject({ host: 'localhost', port: 8080 });
  });
});
