import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ConfirmDialog, DataTable, Drawer, ErrorState, errorMessage, pushToast, Spinner, type Column } from '../../shell/components';
import { QUERY_TYPES, rg, type Selector, type SelectorDraft, type SelectorTestResult } from './api';
import { EMPTY_SELECTOR, leafOptions, parseTags, selectorErrors, selectorSummary, toNodes } from './model';

const COLUMNS: Column<Selector>[] = [
  { key: 'priority', label: 'Priority', type: 'number', width: 80 },
  { key: 'group_path', label: 'Group' },
  { key: 'user_regex', label: 'User regex', render: (v) => String(v ?? '') },
  { key: 'source_regex', label: 'Source regex', render: (v) => String(v ?? '') },
  { key: 'client_tags', label: 'Client tags', render: (v) => (v as string[]).join(', ') },
  { key: 'query_type', label: 'Query type', render: (v) => String(v ?? '') },
];

const blankTest = { user: '', source: '', tags: '', query_type: '' };

export function SelectorsTab() {
  const qc = useQueryClient();
  const sels = useQuery({ queryKey: ['resource_groups', 'selectors'], queryFn: rg.selectors });
  const groups = useQuery({ queryKey: ['resource_groups', 'groups'], queryFn: rg.groups });
  const leaves = useMemo(() => leafOptions(toNodes(groups.data?.items ?? [])), [groups.data]);
  const leafSet = useMemo(() => new Set(leaves.map((l) => l.id)), [leaves]);

  const [editing, setEditing] = useState<number | 'new' | null>(null);
  const [draft, setDraft] = useState<SelectorDraft>(EMPTY_SELECTOR);
  const [tagText, setTagText] = useState('');
  const [deleting, setDeleting] = useState<Selector | null>(null);
  const [test, setTest] = useState(blankTest);
  const [result, setResult] = useState<SelectorTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const invalidate = () => qc.invalidateQueries({ queryKey: ['resource_groups'] });
  const open = (s: Selector | null) => {
    const d: SelectorDraft = s
      ? { group_id: s.group_id, priority: s.priority, user_regex: s.user_regex, source_regex: s.source_regex, client_tags: s.client_tags, query_type: s.query_type }
      : { ...EMPTY_SELECTOR, group_id: leaves[0]?.id ?? 0 };
    setDraft(d);
    setTagText(d.client_tags.join(', '));
    setEditing(s ? s.id : 'new');
  };
  const full: SelectorDraft = { ...draft, client_tags: parseTags(tagText) };
  const errors = selectorErrors(full, leafSet);

  const save = useMutation({
    mutationFn: () => (editing === 'new' ? rg.createSelector(full) : rg.updateSelector(editing as number, full)),
    onSuccess: () => {
      pushToast('Selector saved', 'success');
      setEditing(null);
      void invalidate();
    },
    onError: (e) => pushToast(`Save failed: ${errorMessage(e)}`, 'error'),
  });
  const remove = useMutation({
    mutationFn: (id: number) => rg.deleteSelector(id),
    onSuccess: () => {
      pushToast('Selector deleted', 'success');
      setDeleting(null);
      void invalidate();
    },
    onError: (e) => pushToast(`Delete failed: ${errorMessage(e)}`, 'error'),
  });

  const runTest = async () => {
    setTestError(null);
    try {
      setResult(await rg.test({ user: test.user || null, source: test.source || null, client_tags: parseTags(test.tags), query_type: test.query_type || null }));
    } catch (e) {
      setTestError(errorMessage(e));
    }
  };

  const setD = <K extends keyof SelectorDraft>(k: K, v: SelectorDraft[K]) => setDraft((d) => ({ ...d, [k]: v }));
  const text = (v: string) => (v.trim() === '' ? null : v);

  if (sels.isLoading) return <Spinner label="Loading selectors" />;
  if (sels.error) return <ErrorState error={sels.error} onRetry={() => void sels.refetch()} />;

  return (
    <div>
      <p className="sk-muted">Trino evaluates selectors from the highest priority down; the first match picks the group. Selectors must target leaf groups.</p>
      <div className="sk-row" style={{ gap: 8, marginBottom: 8 }}>
        <button type="button" className="sk-btn sk-btn-primary" onClick={() => open(null)}>
          Add selector
        </button>
      </div>
      <DataTable columns={COLUMNS} rows={sels.data?.items ?? []} height={280} csvName="resource-group-selectors" emptyText="No selectors" onRowClick={(r) => open(r)} />

      <h3>Test a query</h3>
      <div className="sk-row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <input className="sk-input" placeholder="source (e.g. superset)" aria-label="test source" value={test.source} onChange={(e) => setTest({ ...test, source: e.target.value })} />
        <input className="sk-input" placeholder="user" aria-label="test user" value={test.user} onChange={(e) => setTest({ ...test, user: e.target.value })} />
        <input className="sk-input" placeholder="client tags (comma separated)" aria-label="test tags" value={test.tags} onChange={(e) => setTest({ ...test, tags: e.target.value })} />
        <select className="sk-input" aria-label="test query type" value={test.query_type} onChange={(e) => setTest({ ...test, query_type: e.target.value })}>
          <option value="">any type</option>
          {QUERY_TYPES.map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        <button type="button" className="sk-btn" onClick={() => void runTest()}>
          Test
        </button>
      </div>
      {testError && <p style={{ color: 'var(--danger)' }}>{testError}</p>}
      {result && (
        <p role="status">
          {result.matched ? (
            <>
              Lands in <strong>{result.group_path}</strong> via selector #{result.selector?.id} (priority {result.selector?.priority}: {result.selector ? selectorSummary(result.selector) : ''})
            </>
          ) : (
            'No selector matches: Trino would reject this query.'
          )}
        </p>
      )}

      <Drawer
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={editing === 'new' ? 'New selector' : 'Edit selector'}
        footer={
          <div className="sk-row" style={{ gap: 8 }}>
            {editing !== 'new' && editing !== null && (
              <button type="button" className="sk-btn sk-btn-danger" onClick={() => setDeleting(sels.data?.items.find((s) => s.id === editing) ?? null)}>
                Delete
              </button>
            )}
            <button type="button" className="sk-btn sk-btn-primary" disabled={errors.length > 0 || save.isPending} onClick={() => save.mutate()}>
              Save
            </button>
          </div>
        }
      >
        <div style={{ display: 'grid', gap: 8 }}>
          <label>
            Target group (leaf)
            <select className="sk-input" style={{ width: '100%' }} value={draft.group_id} onChange={(e) => setD('group_id', Number(e.target.value))}>
              {leaves.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.path}
                </option>
              ))}
            </select>
          </label>
          <label>
            Priority (higher wins)
            <input className="sk-input" style={{ width: '100%' }} type="number" min={0} value={draft.priority} onChange={(e) => setD('priority', Number(e.target.value))} />
          </label>
          <label>
            User regex
            <input className="sk-input" style={{ width: '100%' }} value={draft.user_regex ?? ''} onChange={(e) => setD('user_regex', text(e.target.value))} />
          </label>
          <label>
            Source regex
            <input className="sk-input" style={{ width: '100%' }} value={draft.source_regex ?? ''} onChange={(e) => setD('source_regex', text(e.target.value))} />
          </label>
          <label>
            Client tags (all must be present)
            <input className="sk-input" style={{ width: '100%' }} value={tagText} onChange={(e) => setTagText(e.target.value)} />
          </label>
          <label>
            Query type
            <select className="sk-input" style={{ width: '100%' }} value={draft.query_type ?? ''} onChange={(e) => setD('query_type', text(e.target.value))}>
              <option value="">any</option>
              {QUERY_TYPES.map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
          </label>
          {errors.length > 0 && <ul style={{ color: 'var(--danger)' }}>{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
        </div>
      </Drawer>
      <ConfirmDialog
        open={deleting !== null}
        title="Delete selector?"
        body={deleting ? `Priority ${deleting.priority} to ${deleting.group_path ?? deleting.group_id}` : ''}
        confirmText="Delete"
        danger
        onConfirm={() => deleting && remove.mutate(deleting.id)}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}
