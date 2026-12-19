import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { DataTable, EmptyState, ErrorState, PageHeader, Spinner, type Column } from '../../shell/components';
import { useCatalogs } from './api';
import { canAdopt, driftTone, isReadOnly, type CatalogRow } from './model';

export default function CatalogList() {
  const navigate = useNavigate();
  const { data, isLoading, error, refetch } = useCatalogs();
  const [filter, setFilter] = useState('');

  const rows = useMemo(() => {
    const all = data ?? [];
    const q = filter.trim().toLowerCase();
    return q ? all.filter((c) => c.name.toLowerCase().includes(q) || (c.connector ?? '').toLowerCase().includes(q)) : all;
  }, [data, filter]);

  const columns: Column<CatalogRow>[] = [
    { key: 'name', label: 'Catalog', width: 180, render: (v) => <span style={{ fontFamily: 'var(--font-mono)' }}>{String(v)}</span> },
    { key: 'connector', label: 'Connector', width: 140, render: (v) => (v ? String(v) : '-') },
    {
      key: 'managed',
      label: 'Managed',
      width: 100,
      render: (v) => <span className="sk-badge" data-tone={v === false ? 'muted' : 'info'}>{v === false ? 'no' : 'managed'}</span>,
    },
    {
      key: 'drift',
      label: 'Drift',
      width: 130,
      render: (v) => {
        const s = typeof v === 'string' ? v : '';
        return (
          <span className="sk-badge" data-tone={driftTone(s)} data-drift={s}>
            {s ? s.replace('_', ' ') : 'unknown'}
          </span>
        );
      },
    },
    { key: 'desired_state', label: 'Desired state', width: 120, render: (v) => (v ? String(v) : '-') },
    { key: 'current_version', label: 'Version', type: 'number', width: 80, render: (v) => (v == null ? '-' : `v${String(v)}`) },
    {
      key: 'name',
      label: 'Access',
      width: 110,
      render: (_v, row) => (isReadOnly(row) ? (canAdopt(row) ? 'adopt' : 'read-only') : 'editable'),
    },
  ];

  if (isLoading) return <Spinner label="Loading catalogs" />;
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} />;

  return (
    <div>
      <PageHeader
        title="Catalogs"
        subtitle="Managed catalogs with drift against Trino. Edits drop and recreate the catalog (brief outage). Secrets are stored in plaintext in the Trino catalog store."
        actions={
          <Link className="sk-btn" to="/admin/catalogs/new">
            New catalog
          </Link>
        }
      />
      <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
        <input
          type="search"
          aria-label="Filter catalogs"
          placeholder="Filter by name or connector"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          style={{ minWidth: 260 }}
        />
      </div>
      {rows.length === 0 ? (
        <EmptyState title="No catalogs" description="Create one with New catalog, or adopt a static catalog from its detail page." />
      ) : (
        <DataTable
          columns={columns}
          rows={rows}
          csvName="catalogs"
          onRowClick={(row) => navigate(`/admin/catalogs/${encodeURIComponent(row.name)}`)}
        />
      )}
    </div>
  );
}
