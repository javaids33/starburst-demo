import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { DataTable, EmptyState, ErrorState, Spinner, StatusBadge, type Column } from '../../shell/components';
import { replApi, useCatalogs, useWrite } from './api';
import { isJdbc, type CatalogRow, type TestResult } from './model';

export default function SourcesTab() {
  const { data, isLoading, error, refetch } = useCatalogs();
  const [results, setResults] = useState<Record<string, TestResult | 'running'>>({});
  const test = useWrite(async (name: string) => {
    setResults((r) => ({ ...r, [name]: 'running' }));
    try {
      const res = await replApi.testSource(name);
      setResults((r) => ({ ...r, [name]: res }));
    } catch (e) {
      setResults((r) => ({ ...r, [name]: { ok: false, error: e instanceof Error ? e.message : String(e) } }));
    }
  }, (n) => `Tested ${n}`);
  const rows = useMemo(() => (data ?? []).filter((c) => isJdbc(c.connector)), [data]);

  const cols: Column<CatalogRow>[] = [
    { key: 'name', label: 'Source catalog', width: 200 },
    { key: 'connector', label: 'Connector', width: 140 },
    { key: 'desired_state', label: 'State', width: 110, render: (v) => (v ? <StatusBadge state={String(v)} /> : '-') },
    {
      key: 'test', label: 'Connection', width: 260,
      render: (_v, row) => {
        const r = results[row.name];
        if (r === 'running') return <Spinner />;
        if (!r) return <span className="sk-muted">not tested</span>;
        return r.ok ? <span>OK{r.latency_ms != null ? ` (${r.latency_ms} ms)` : ''}</span> : <span title={r.error ?? ''}>Failed: {r.error ?? 'unknown'}</span>;
      },
    },
    {
      key: 'actions', label: '', width: 90,
      render: (_v, row) => (
        <button type="button" className="sk-btn" aria-label={`Test ${row.name}`} onClick={() => test.mutate(row.name)}>
          Test
        </button>
      ),
    },
  ];

  if (isLoading) return <Spinner label="Loading sources" />;
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} />;
  return (
    <div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8 }}>
        <span className="sk-muted">Add source:</span>
        {['postgresql', 'mysql', 'sqlserver'].map((c) => (
          <Link key={c} className="sk-btn" to={`/admin/catalogs/new?connector=${c}`}>
            {c}
          </Link>
        ))}
        <Link to="/admin/catalogs/new">other connector...</Link>
      </div>
      {rows.length === 0 ? (
        <EmptyState title="No JDBC sources yet" description="Add a database as a catalog, then create a replication job from it." />
      ) : (
        <DataTable columns={cols} rows={rows} height={360} csvName="repl-sources" />
      )}
    </div>
  );
}
