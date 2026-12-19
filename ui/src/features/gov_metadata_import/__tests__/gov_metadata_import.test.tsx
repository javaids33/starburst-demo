import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Suspense } from 'react';
import Mod from '../index';
import Page from '../Page';
import { changeSummary, exportUrl, formatFromFilename, importUrl, type ImportReport } from '../importFormat';

const report = (dryRun: boolean): ImportReport => ({
  dry_run: dryRun,
  total: 2,
  created: 1,
  updated: 0,
  skipped: 0,
  errors: [{ line: 3, message: 'invalid fqn: \'c..bad\'' }],
  rows: [
    {
      line: 1,
      fqn: 'c.s.a',
      outcome: 'created',
      changes: { contacts: { owner: 'bob' }, tags: { sensitivity: 'pii' } },
      protected: [],
    },
  ],
});

function stubApi() {
  const calls: string[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL) => {
    const u = String(input);
    calls.push(u);
    if (u.startsWith('/api/v1/features')) {
      return new Response(JSON.stringify([{ id: 'gov_tags', title: 'Governance tags', status: 'ok' }]), { status: 200 });
    }
    if (u.includes('/api/v1/gov_metadata_import/import')) {
      return new Response(JSON.stringify(report(u.includes('dry_run=true'))), { status: 200 });
    }
    return new Response(JSON.stringify({ detail: 'not found' }), { status: 404 });
  });
  vi.stubGlobal('fetch', fn);
  return { fn, calls };
}

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <Suspense fallback="loading">{ui}</Suspense>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('gov_metadata_import helpers', () => {
  it('detects yaml and csv by extension only', () => {
    expect(formatFromFilename('tags.YAML')).toBe('yaml');
    expect(formatFromFilename('tags.yml')).toBe('yaml');
    expect(formatFromFilename('tags.csv')).toBe('csv');
    expect(formatFromFilename('tags.json')).toBeNull();
    expect(formatFromFilename('tags')).toBeNull();
  });

  it('builds import and export URLs under the feature API', () => {
    expect(importUrl({ dryRun: true, overwrite: false })).toBe(
      '/api/v1/gov_metadata_import/import?dry_run=true&overwrite=false',
    );
    expect(exportUrl('csv')).toBe('/api/v1/gov_metadata_import/export?format=csv');
  });

  it('summarises the changes of one row', () => {
    const row = report(true).rows[0];
    expect(changeSummary(row)).toBe('owner=bob, tag sensitivity=pii');
  });
});

describe('gov_metadata_import module', () => {
  it('registers under governance/import in the Governance section', async () => {
    expect(Mod.id).toBe('gov_metadata_import');
    expect(Mod.path).toBe('governance/import');
    expect(Mod.section).toBe('Governance');
  });
});

describe('Import dialog', () => {
  it('dry run previews without writing, then import is enabled for the same file', async () => {
    const { calls } = stubApi();
    wrap(<Page />);
    await userEvent.click(await screen.findByText('Import file'));
    const input = await screen.findByLabelText('metadata file');
    await userEvent.upload(input, new File(['- fqn: c.s.a\n'], 'tags.yaml', { type: 'text/yaml' }));

    const importBtn = screen.getByRole('button', { name: 'Import' });
    expect(importBtn).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Preview (dry run)' }));
    expect(await screen.findByTestId('gmi-report')).toBeTruthy();
    expect(screen.getByTestId('gmi-errors').textContent).toContain('invalid fqn');
    expect(screen.getByTestId('gmi-rows').textContent).toContain('owner=bob');
    expect(calls.some((u) => u.includes('dry_run=true'))).toBe(true);

    await waitFor(() => expect(screen.getByRole('button', { name: 'Import' })).toBeEnabled());
    await userEvent.click(screen.getByRole('button', { name: 'Import' }));
    await waitFor(() => expect(calls.some((u) => u.includes('dry_run=false'))).toBe(true));
  });

  it('rejects unsupported file types without calling the API', async () => {
    const { calls } = stubApi();
    wrap(<Page />);
    await userEvent.click(await screen.findByText('Import file'));
    const input = await screen.findByLabelText('metadata file');
    await userEvent.upload(input, new File(['{}'], 'tags.json', { type: 'application/json' }));
    expect(screen.getByRole('button', { name: 'Preview (dry run)' })).toBeDisabled();
    expect(calls.some((u) => u.includes('/import'))).toBe(false);
  });
});
