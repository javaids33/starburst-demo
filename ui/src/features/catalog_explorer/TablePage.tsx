import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { runSql, openInEditor } from '../../shell/trino';
import { getFeaturePanels, TableExtensionsView } from '../../shell/extensions';
import {
  ConfirmDialog,
  DataTable,
  ErrorState,
  KeyValueList,
  Modal,
  PageHeader,
  RelativeTime,
  Spinner,
  SqlBlock,
  Tabs,
  useToast,
  type Column,
} from '../../shell/components';
import { catalogsHref, isForbidden, qid, tablePath, useTableDetail, type TableDetail } from './lib';
import { useAdmin } from './admin';
import { TagChips } from './Chips';

interface Ref {
  catalog: string;
  schema: string;
  table: string;
}

function useFail() {
  const toast = useToast();
  const { forbid } = useAdmin();
  return (e: unknown) => {
    if (isForbidden(e)) forbid();
    toast.error(e instanceof Error ? e.message : String(e));
  };
}

function InlineComment({ value, onSave, label }: { value: string; onSave: (v: string) => Promise<void>; label: string }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value);
  if (!editing)
    return (
      <span className="ce-inline">
        <span>{value || <span className="sk-muted">(no comment)</span>}</span>
        <button type="button" className="sk-btn ce-edit-btn" aria-label={`Edit ${label}`} onClick={() => { setText(value); setEditing(true); }}>
          Edit
        </button>
      </span>
    );
  return (
    <span className="ce-inline">
      <input className="sk-input" aria-label={label} value={text} onChange={(e) => setText(e.target.value)} />
      <button
        type="button"
        className="sk-btn sk-btn-primary"
        onClick={async () => {
          await onSave(text);
          setEditing(false);
        }}
      >
        Save
      </button>
      <button type="button" className="sk-btn" onClick={() => setEditing(false)}>
        Cancel
      </button>
    </span>
  );
}

function Overview({ t, d }: { t: Ref; d: TableDetail }) {
  const qc = useQueryClient();
  const toast = useToast();
  const fail = useFail();
  const save = async (comment: string) => {
    try {
      await api.put(`${tablePath(t.catalog, t.schema, t.table)}/comment`, { comment });
      toast.success('Comment saved');
      await qc.invalidateQueries({ queryKey: ['ce', 'table', t.catalog, t.schema, t.table] });
    } catch (e) {
      fail(e);
      throw e;
    }
  };
  return (
    <KeyValueList
      items={[
        { label: 'Name', value: <span className="sk-mono">{`${t.catalog}.${t.schema}.${t.table}`}</span> },
        { label: 'Type', value: d.type },
        { label: 'Connector', value: d.connector },
        ...(d.meta ? [{ label: 'Governance', value: <TagChips m={d.meta} /> }] : []),
        ...(d.meta?.owner ? [{ label: 'Owner', value: d.meta.team ? `${d.meta.owner} (${d.meta.team})` : d.meta.owner }] : []),
        ...(d.meta?.health != null ? [{ label: 'Health', value: `${d.meta.health}${d.meta.health_flags.length ? ` (${d.meta.health_flags.join(', ')})` : ''}` }] : []),
        { label: 'Columns', value: d.columns.length },
        ...(d.last_refreshed ? [{ label: 'Last refreshed', value: <RelativeTime value={d.last_refreshed} /> }] : []),
        { label: 'Comment', value: <InlineComment label="Table comment" value={d.comment ?? ''} onSave={(v) => save(v).catch(() => undefined)} /> },
      ]}
    />
  );
}

function Columns({ t, d }: { t: Ref; d: TableDetail }) {
  const qc = useQueryClient();
  const fail = useFail();
  const toast = useToast();
  const save = async (col: string, comment: string) => {
    try {
      await api.put(`${tablePath(t.catalog, t.schema, t.table)}/columns/${encodeURIComponent(col)}/comment`, { comment });
      toast.success(`Comment saved for ${col}`);
      await qc.invalidateQueries({ queryKey: ['ce', 'table', t.catalog, t.schema, t.table] });
    } catch (e) {
      fail(e);
    }
  };
  return (
    <table className="ce-cols" style={{ width: '100%', borderCollapse: 'collapse' }}>
      <thead>
        <tr style={{ textAlign: 'left' }}>
          <th>#</th>
          <th>Name</th>
          <th>Type</th>
          <th>Nullable</th>
          <th>Comment</th>
        </tr>
      </thead>
      <tbody>
        {d.columns.map((c, i) => (
          <tr key={c.name} style={{ height: 'var(--row-h)', borderTop: '1px solid var(--border)' }}>
            <td className="sk-muted">{i + 1}</td>
            <td className="sk-mono">{c.name}</td>
            <td className="sk-mono">{c.type}</td>
            <td>{c.nullable ? 'yes' : 'no'}</td>
            <td>
              <InlineComment label={`Comment for ${c.name}`} value={c.comment ?? ''} onSave={(v) => save(c.name, v)} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ResultTable({ sql, name, maxRows }: { sql: string; name: string; maxRows?: number }) {
  const q = useQuery({
    queryKey: ['ce', 'sql', sql],
    queryFn: () => runSql(sql, { maxRows, source: 'console-catalog_explorer' }),
    retry: false,
  });
  if (q.isLoading) return <Spinner label="Running query" />;
  if (q.error) return <ErrorState error={q.error} />;
  const r = q.data;
  if (!r) return null;
  if (r.error) return <ErrorState error={new Error(r.error.message)} />;
  const columns: Column[] = r.columns.map((c, i) => ({ key: `c${i}`, label: c.name }));
  const rows = r.rows.map((row) => Object.fromEntries(row.map((v, i) => [`c${i}`, v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : v])));
  return (
    <div>
      <DataTable columns={columns} rows={rows} csvName={name} height={420} />
    </div>
  );
}

const fq = (t: Ref) => `${qid(t.catalog)}.${qid(t.schema)}.${qid(t.table)}`;

function Maintenance({ t }: { t: Ref }) {
  const fail = useFail();
  const [pending, setPending] = useState<{ action: string; params: Record<string, string>; label: string } | null>(null);
  const [result, setResult] = useState<{ sql: string; columns: string[]; rows: unknown[][]; error: string | null } | null>(null);
  const [retention, setRetention] = useState('7d');
  const actions = [
    { action: 'optimize', label: 'Optimize', params: {} as Record<string, string> },
    { action: 'expire_snapshots', label: 'Expire snapshots', params: { retention_threshold: retention } },
    { action: 'remove_orphan_files', label: 'Remove orphan files', params: { retention_threshold: retention } },
    { action: 'drop_extended_stats', label: 'Drop extended stats', params: {} },
    { action: 'analyze', label: 'Analyze', params: {} },
  ];
  const run = async () => {
    if (!pending) return;
    const p = pending;
    setPending(null);
    try {
      const r = await api.post<{ sql: string; columns: ({ name: string } | string)[]; rows: unknown[][]; error: unknown }>('/catalog_explorer/maintenance', {
        ...t,
        action: p.action,
        params: p.params,
      });
      const err = r.error ? (typeof r.error === 'string' ? r.error : ((r.error as { message?: string }).message ?? JSON.stringify(r.error))) : null;
      setResult({ sql: r.sql, columns: (r.columns ?? []).map((c) => (typeof c === 'string' ? c : c.name)), rows: r.rows ?? [], error: err });
    } catch (e) {
      fail(e);
    }
  };
  return (
    <div>
      <label className="sk-muted">
        Retention threshold{' '}
        <input className="sk-input" aria-label="Retention threshold" style={{ width: 80 }} value={retention} onChange={(e) => setRetention(e.target.value)} />
      </label>
      <div className="ce-inline" style={{ margin: '8px 0', flexWrap: 'wrap' }}>
        {actions.map((a) => (
          <button key={a.action} className="sk-btn" onClick={() => setPending(a)}>
            {a.label}
          </button>
        ))}
      </div>
      {result && (
        <div>
          <SqlBlock sql={result.sql} height={60} />
          {result.error ? (
            <ErrorState error={new Error(result.error)} />
          ) : (
            <table aria-label="Maintenance result">
              <thead>
                <tr>{result.columns.map((c) => <th key={c} style={{ textAlign: 'left', paddingRight: 16 }}>{c}</th>)}</tr>
              </thead>
              <tbody>
                {result.rows.map((r, i) => (
                  <tr key={i}>{r.map((v, j) => <td key={j} className="sk-mono">{String(v)}</td>)}</tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
      <ConfirmDialog
        open={!!pending}
        title={`Run ${pending?.label ?? ''}`}
        body={`Run ${pending?.label.toLowerCase()} on ${t.catalog}.${t.schema}.${t.table}?`}
        confirmText="Run"
        onConfirm={run}
        onCancel={() => setPending(null)}
      />
    </div>
  );
}

function Actions({ t, d }: { t: Ref; d: TableDetail }) {
  const { admin } = useAdmin();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const fail = useFail();
  const [drop, setDrop] = useState(false);
  const [rename, setRename] = useState(false);
  const [newName, setNewName] = useState('');
  const doDrop = async () => {
    try {
      await api.del(tablePath(t.catalog, t.schema, t.table), { confirm: t.table });
      toast.success(`Dropped ${t.table}`);
      setDrop(false);
      await qc.invalidateQueries({ queryKey: ['ce', 'tree'] });
      navigate(catalogsHref(t.catalog, t.schema));
    } catch (e) {
      setDrop(false);
      fail(e);
    }
  };
  const doRename = async () => {
    try {
      await api.post(`${tablePath(t.catalog, t.schema, t.table)}/rename`, { new_name: newName, confirm: t.table });
      toast.success(`Renamed to ${newName}`);
      setRename(false);
      await qc.invalidateQueries({ queryKey: ['ce', 'tree'] });
      navigate(catalogsHref(t.catalog, t.schema, newName));
    } catch (e) {
      setRename(false);
      fail(e);
    }
  };
  return (
    <>
      <button className="sk-btn" onClick={() => openInEditor(navigate, `SELECT * FROM ${fq(t)} LIMIT 100`, { catalog: t.catalog, schema: t.schema })}>
        Open in editor
      </button>
      {admin && (
        <>
          <button className="sk-btn" onClick={() => { setNewName(''); setRename(true); }}>Rename</button>
          <button className="sk-btn sk-btn-danger" onClick={() => setDrop(true)}>Drop</button>
        </>
      )}
      <Modal
        open={rename}
        onClose={() => setRename(false)}
        title="Rename"
        footer={
          <>
            <button className="sk-btn" onClick={() => setRename(false)}>Cancel</button>
            <button className="sk-btn sk-btn-primary" disabled={!newName} onClick={doRename}>Rename</button>
          </>
        }
      >
        <label>
          New name
          <input className="sk-input" style={{ display: 'block', width: '100%' }} aria-label="New name" value={newName} onChange={(e) => setNewName(e.target.value)} />
        </label>
      </Modal>
      <ConfirmDialog
        open={drop}
        danger
        title={`Drop ${d.type === 'VIEW' ? 'view' : 'table'}`}
        body={`This permanently drops ${t.catalog}.${t.schema}.${t.table}.`}
        confirmText="Drop"
        typedName={t.table}
        onConfirm={doDrop}
        onCancel={() => setDrop(false)}
      />
    </>
  );
}

export function TablePage({ catalog, schema, table }: Ref) {
  const t = { catalog, schema, table };
  const q = useTableDetail(catalog, schema, table);
  if (q.isLoading) return <Spinner label="Loading table" />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  const isView = d.type.toUpperCase().includes('VIEW');
  const ctx = { ...t, connector: d.connector };
  const panels = getFeaturePanels('table.sidebar');
  const tabs = [
    { id: 'overview', label: 'Overview', content: <Overview t={t} d={d} /> },
    { id: 'columns', label: 'Columns', content: <Columns t={t} d={d} /> },
    { id: 'sample', label: 'Sample', content: <ResultTable name={`${table}_sample`} maxRows={100} sql={`SELECT * FROM ${fq(t)} LIMIT 100`} /> },
    { id: 'ddl', label: 'DDL', content: <SqlBlock sql={d.ddl} height={300} /> },
    ...(isView ? [] : [{ id: 'stats', label: 'Stats', content: <ResultTable name={`${table}_stats`} sql={`SHOW STATS FOR ${fq(t)}`} /> }]),
    ...(d.is_iceberg && !isView ? [{ id: 'maintenance', label: 'Maintenance', content: <Maintenance t={t} /> }] : []),
  ];
  return (
    <div>
      <div className="sk-muted"><Link to={catalogsHref(catalog)}>{catalog}</Link> / <Link to={catalogsHref(catalog, schema)}>{schema}</Link></div>
      <PageHeader
        title={table}
        subtitle={
          <span className="ce-badges">
            <span>{d.type}</span>
            <span className="sk-muted">connector: {d.connector}</span>
            {d.meta && <TagChips m={d.meta} />}
            {d.meta?.owner && <span className="sk-muted">owner: {d.meta.owner}</span>}
            {d.meta?.last_updated && (
              <span className="sk-muted">
                updated <RelativeTime value={d.meta.last_updated} />
              </span>
            )}
            {d.meta && d.meta.reads_30d > 0 && <span className="sk-muted">{d.meta.reads_30d} reads / 30d</span>}
          </span>
        }
        actions={<Actions t={t} d={d} />}
      />
      <div className="ce-body" data-sidebar={panels.length > 0}>
        <div>
          <Tabs tabs={tabs} urlParam="tab" />
          <div style={{ marginTop: 16 }}>
            <TableExtensionsView table={t} connector={d.connector} />
          </div>
        </div>
        {panels.length > 0 && (
          <div className="ce-side">
            {panels.map((p) => (
              <p.Component key={p.id} {...ctx} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
