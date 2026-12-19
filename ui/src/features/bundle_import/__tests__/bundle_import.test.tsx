import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import Page from '../Page';
import { actionTone, countByAction, defaultSelection, missingSecretRefs, type ImportPlan, type PlanItem } from '../model';

const P = '/api/v1/bundle_import/plans/p1';

const createItem: PlanItem = {
  id: 'i1',
  provider: 'schemas',
  fqn: 'iceberg.demo',
  action: 'create',
  sql: 'CREATE SCHEMA IF NOT EXISTS iceberg.demo',
};
const blockedItem: PlanItem = {
  id: 'i2',
  provider: 'catalogs',
  fqn: 'pg_ext',
  action: 'blocked',
  sql: null,
  secret_refs: ['catalogs.pg_ext.password'],
  missing_secrets: ['catalogs.pg_ext.password'],
  reason: 'secret missing',
};
const noopItem: PlanItem = {
  id: 'i3',
  provider: 'ddl',
  fqn: 'iceberg.demo.t',
  action: 'noop',
  sql: 'CREATE TABLE iceberg.demo.t (a integer)',
};

function plan(items: PlanItem[]): ImportPlan {
  return { id: 'p1', bundle_sha: 'f'.repeat(64), source_env: 'dev', created_at: '2025-01-01T00:00:00Z', status: 'planned', items };
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function uploadFile(name = 'promo.tcbundle') {
  const input = (await screen.findByLabelText('Bundle file')) as HTMLInputElement;
  const file = new File(['zip-bytes'], name, { type: 'application/zip' });
  fireEvent.change(input, { target: { files: [file] } });
}

function postsTo(f: ReturnType<typeof mockFetch>, suffix: string) {
  return f.mock.calls.filter(([u, init]) => String(u).endsWith(suffix) && init?.method === 'POST');
}

describe('bundle_import module', () => {
  it('registers under Admin, nested under bundle_export at admin/promotion/import', () => {
    expect(mod.id).toBe('bundle_import');
    expect(mod.section).toBe('Admin');
    expect(mod.parent).toBe('bundle_export');
    expect(mod.path).toBe('admin/promotion/import');
    expect(mod.path.endsWith('/*')).toBe(false);
  });
});

describe('pure helpers', () => {
  it('default selection skips blocked and noop items', () => {
    expect(defaultSelection([createItem, blockedItem, noopItem])).toEqual(['i1']);
  });

  it('missing secret refs are unique, sorted and only from blocked items', () => {
    const extra: PlanItem = { ...blockedItem, id: 'i4', missing_secrets: ['a.key', 'catalogs.pg_ext.password'] };
    expect(missingSecretRefs([blockedItem, extra, createItem])).toEqual(['a.key', 'catalogs.pg_ext.password']);
  });

  it('counts by action and maps tones, unknown actions are muted', () => {
    expect(countByAction([createItem, blockedItem, createItem])).toEqual({ create: 2, blocked: 1 });
    expect(actionTone('create')).toBe('success');
    expect(actionTone('conflict')).toBe('danger');
    expect(actionTone('mystery')).toBe('muted');
  });
});

describe('bundle_import page', () => {
  const features = { '/api/v1/features': [{ id: 'bundle_import', title: 'Bundle import', status: 'ok' }] };
  const envs = { '/api/v1/environments/envs': { items: [{ name: 'uat', kind: 'uat' }, { name: 'prod', kind: 'prod' }], total: 2 } };
  const exportsList = {
    '/api/v1/bundle_export/exports': { items: [{ id: 'e1', created_at: '2025-01-01', sha256: 'abcdef0123456789' }], total: 1 },
  };

  it('shows a not-available notice when the API feature is not installed', async () => {
    mockFetch({ '/api/v1/features': [{ id: 'bundle_import', title: 'x', status: 'failed' }], ...envs, ...exportsList });
    renderPage();
    expect(await screen.findByText('Bundle import is not available')).toBeInTheDocument();
  });

  it('uploads a bundle, renders the plan with colored actions and SQL preview', async () => {
    const f = mockFetch({
      ...features,
      ...envs,
      ...exportsList,
      [P + '/results']: { items: [], total: 0 },
      [P]: plan([createItem, noopItem]),
      '/api/v1/bundle_import/plans': () => plan([createItem, noopItem]),
    });
    renderPage();
    await uploadFile();

    const row = (await screen.findByLabelText('select iceberg.demo')).closest('tr')!;
    expect(row.querySelector('.bi-chip')).toHaveAttribute('data-tone', 'success');
    expect(within(row).getByText('Show SQL')).toBeInTheDocument();
    expect(row.querySelector('.bi-sql')).toHaveTextContent('CREATE SCHEMA IF NOT EXISTS iceberg.demo');

    const upload = postsTo(f, '/bundle_import/plans');
    expect(upload).toHaveLength(1);
    expect(upload[0][1]!.body).toBeInstanceOf(FormData);
    expect((upload[0][1]!.body as FormData).get('file')).toBeInstanceOf(File);
  });

  it('blocked items cannot be selected until secrets are stored, then they become applicable', async () => {
    let phase: 'blocked' | 'ok' = 'blocked';
    const current = () => (phase === 'blocked' ? plan([createItem, blockedItem]) : plan([createItem, { ...blockedItem, action: 'create', missing_secrets: [] }]));
    const f = mockFetch({
      ...features,
      ...envs,
      ...exportsList,
      [P + '/secrets']: () => {
        phase = 'ok';
        return current();
      },
      [P + '/results']: { items: [], total: 0 },
      [P]: () => current(),
      '/api/v1/bundle_import/plans': () => current(),
    });
    renderPage();
    await uploadFile();

    const blockedBox = await screen.findByLabelText('select pg_ext');
    expect(blockedBox).toBeDisabled();
    expect(blockedBox).not.toBeChecked();
    // the default selection is applied in an effect after the plan renders
    await waitFor(() => expect(screen.getByLabelText('select iceberg.demo')).toBeChecked());

    const form = screen.getByLabelText('Missing secrets');
    const secret = within(form).getByLabelText('secret catalogs.pg_ext.password');
    expect(secret).toHaveAttribute('type', 'password');
    const store = within(form).getByRole('button', { name: 'Store secrets' });
    expect(store).toBeDisabled();
    fireEvent.change(secret, { target: { value: 'hunter2' } });
    fireEvent.click(store);

    await waitFor(() => expect(postsTo(f, '/secrets')).toHaveLength(1));
    expect(JSON.parse(postsTo(f, '/secrets')[0][1]!.body as string)).toEqual({ 'catalogs.pg_ext.password': 'hunter2' });
    // The value is never rendered back.
    expect(document.body.textContent).not.toContain('hunter2');

    await waitFor(() => expect(screen.getByLabelText('select pg_ext')).not.toBeDisabled());
    expect(screen.getByLabelText('select pg_ext')).toBeChecked();
    expect(screen.queryByLabelText('Missing secrets')).not.toBeInTheDocument();
  });

  it('applies the checked items with the chosen conflict mode and shows the log', async () => {
    let applied = false;
    const f = mockFetch({
      ...features,
      ...envs,
      ...exportsList,
      [P + '/apply']: () => {
        applied = true;
        return { items: [] };
      },
      [P + '/results']: () => ({
        items: applied ? [{ item_id: 'i1', status: 'ok', sql: null, error: null, ts: '2025-01-01T00:00:00Z' }] : [],
        total: applied ? 1 : 0,
      }),
      [P]: () => plan([createItem, noopItem]),
      '/api/v1/bundle_import/plans': () => plan([createItem, noopItem]),
    });
    renderPage();
    await uploadFile();

    await screen.findByLabelText('select iceberg.demo');
    fireEvent.change(screen.getByLabelText('On conflict'), { target: { value: 'fail' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply 1 item' }));

    await waitFor(() => expect(postsTo(f, '/apply')).toHaveLength(1));
    expect(JSON.parse(postsTo(f, '/apply')[0][1]!.body as string)).toEqual({ item_ids: ['i1'], on_conflict: 'fail' });
    const log = await screen.findByLabelText('Apply log');
    expect(within(log).getByText('ok')).toBeInTheDocument();
    expect(within(log).getByText('iceberg.demo')).toBeInTheDocument();
  });

  it('unchecking everything disables Apply', async () => {
    mockFetch({
      ...features,
      ...envs,
      ...exportsList,
      [P + '/results']: { items: [], total: 0 },
      [P]: () => plan([createItem]),
      '/api/v1/bundle_import/plans': () => plan([createItem]),
    });
    renderPage();
    await uploadFile();
    const box = await screen.findByLabelText('select iceberg.demo');
    fireEvent.click(box);
    expect(screen.getByRole('button', { name: 'Apply 0 items' })).toBeDisabled();
  });

  it('shows the server error when a tampered bundle is rejected', async () => {
    mockFetch({
      ...features,
      ...envs,
      ...exportsList,
      '/api/v1/bundle_import/plans': () => new Response(JSON.stringify({ detail: 'sha256 mismatch: bundle was modified' }), { status: 400 }),
    });
    renderPage();
    await uploadFile('tampered.tcbundle');
    expect(await screen.findByText('sha256 mismatch: bundle was modified')).toBeInTheDocument();
    expect(screen.queryByLabelText('Apply log')).not.toBeInTheDocument();
  });

  it('pushes an export to a chosen environment', async () => {
    const f = mockFetch({
      ...features,
      ...envs,
      ...exportsList,
      '/api/v1/bundle_import/push': () => ({ status: 'planned', plan_id: 'remote-1' }),
    });
    renderPage();
    const push = await screen.findByRole('button', { name: 'Push' });
    expect(push).toBeDisabled();
    fireEvent.change(await screen.findByLabelText('Export'), { target: { value: 'e1' } });
    fireEvent.change(screen.getByLabelText('Target environment'), { target: { value: 'prod' } });
    expect(push).not.toBeDisabled();
    fireEvent.click(push);
    await waitFor(() => expect(postsTo(f, '/bundle_import/push')).toHaveLength(1));
    expect(JSON.parse(postsTo(f, '/bundle_import/push')[0][1]!.body as string)).toEqual({ export_id: 'e1', env: 'prod' });
    expect(await screen.findByText(/Pushed to prod \(plan remote-1\): planned/)).toBeInTheDocument();
  });
});

describe('API item shape', () => {
  it('maps item_id/name/payload.sql and hides noop rows by default', async () => {
    const { normalizePlan } = await import('../model');
    const p = normalizePlan({
      id: 'p', bundle_sha: 'x', source_env: null, created_at: '', status: 'planned',
      items: [
        { item_id: 'a', provider: 'ddl', kind: 'table', name: 'iceberg.demo.t', action: 'create', payload: { sql: ['CREATE TABLE t (a int)'] } },
        { item_id: 'b', provider: 'jobs', kind: 'job', name: 'nightly', action: 'noop', summary: 'identical' },
      ] as never,
    });
    expect(p.items[0]).toMatchObject({ id: 'a', fqn: 'iceberg.demo.t', sql: 'CREATE TABLE t (a int)' });
    expect(defaultSelection(p.items)).toEqual(['a']);
  });
});
