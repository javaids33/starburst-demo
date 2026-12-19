import { useState } from 'react';
import { ConfirmDialog, DataTable, EmptyState, ErrorState, SqlDiff, Spinner, type Column } from '../../shell/components';
import { catalogApi, useWrite, useVersions } from './api';
import { currentVersion, sortedJson, type CatalogVersion } from './model';

export interface VersionsTabProps {
  name: string;
  currentVersionNo?: number | null;
  readOnly: boolean;
}

export default function VersionsTab({ name, currentVersionNo, readOnly }: VersionsTabProps) {
  const { data, isLoading, error, refetch } = useVersions(name);
  const [compare, setCompare] = useState<number | null>(null);
  const [rollbackTo, setRollbackTo] = useState<number | null>(null);

  const rollback = useWrite(
    (v: number) => catalogApi.rollback(name, v),
    (v) => `Rolled ${name} back to v${v}`,
  );

  if (isLoading) return <Spinner label="Loading versions" />;
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} />;
  const versions = [...(data ?? [])].sort((a, b) => b.version - a.version);
  if (versions.length === 0) return <EmptyState title="No versions" description="Versions appear after the catalog is created or edited." />;

  const live = currentVersion(versions, currentVersionNo);
  const other = versions.find((v) => v.version === compare);

  const columns: Column<CatalogVersion>[] = [
    { key: 'version', label: 'Version', type: 'number', width: 90, render: (v) => `v${String(v)}` },
    { key: 'created_at', label: 'Created', type: 'time', width: 180, render: (v) => (v ? String(v).replace('T', ' ').slice(0, 19) : '-') },
    { key: 'created_by', label: 'By', width: 140, render: (v) => (v ? String(v) : '-') },
    { key: 'note', label: 'Note', render: (v) => (v ? String(v) : '') },
    {
      key: 'actions',
      label: 'Actions',
      width: 240,
      render: (_v, row) => {
        const isLive = live?.version === row.version;
        return (
          <span style={{ display: 'flex', gap: 6 }}>
            {isLive && <span className="sk-badge" data-tone="success">live</span>}
            {!isLive && (
              <button type="button" className="sk-btn" onClick={() => setCompare(row.version)} aria-label={`Compare v${row.version} with live`}>
                Compare
              </button>
            )}
            {!isLive && !readOnly && (
              <button type="button" className="sk-btn" onClick={() => setRollbackTo(row.version)} aria-label={`Rollback to v${row.version}`}>
                Rollback
              </button>
            )}
          </span>
        );
      },
    },
  ];

  return (
    <div style={{ display: 'grid', gap: 12 }}>
      <DataTable columns={columns} rows={versions} csvName={`${name}-versions`} sortable={false} height={260} />
      {other && live && (
        <section aria-label="Version diff">
          <div className="sk-muted" style={{ marginBottom: 4 }}>
            Diff: v{other.version} (left) against live v{live.version} (right). Secrets show as **** on both sides.
          </div>
          <SqlDiff original={sortedJson(other.properties)} modified={sortedJson(live.properties)} height={300} />
        </section>
      )}
      <ConfirmDialog
        open={rollbackTo != null}
        title={`Roll back ${name} to v${rollbackTo ?? ''}?`}
        body={
          <div>
            <p>This re-applies v{rollbackTo} as a drop + create, so the catalog is unavailable for a short time.</p>
            <p className="sk-muted">Secrets are never returned by the API. Re-enter any secret the catalog needs after the rollback.</p>
          </div>
        }
        confirmText="Confirm rollback"
        danger
        onCancel={() => setRollbackTo(null)}
        onConfirm={() => {
          const v = rollbackTo;
          setRollbackTo(null);
          if (v != null) rollback.mutate(v);
        }}
      />
    </div>
  );
}
