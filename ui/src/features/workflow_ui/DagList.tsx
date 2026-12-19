import { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, StatusBadge, type Column } from '../../shell/components';
import { useDagSchedules, useDags, type DagRow } from './api';

type Row = DagRow & { schedule: string; [k: string]: unknown };

export function DagList() {
  const nav = useNavigate();
  const dags = useDags();
  const sched = useDagSchedules();
  const rows: Row[] = useMemo(() => {
    const by = new Map<string, string>();
    (sched.data?.items ?? []).forEach((s) => {
      if (s.enabled) by.set(s.target_id, s.cron);
    });
    return (dags.data?.items ?? []).map((d) => ({ ...d, schedule: by.get(d.id) ?? '' }));
  }, [dags.data, sched.data]);

  const columns: Column<Row>[] = [
    {
      key: 'name',
      label: 'Name',
      render: (v, r) => (
        <span>
          {String(v)} {r.generated && <span className="sk-badge" data-tone="info">generated</span>}
        </span>
      ),
    },
    { key: 'team', label: 'Team' },
    { key: 'last_state', label: 'Last run', render: (v) => (v ? <StatusBadge state={String(v)} /> : <span className="wf-muted">never</span>) },
    { key: 'schedule', label: 'Schedule', render: (v) => (v ? <code>{String(v)}</code> : <span className="wf-muted">none</span>) },
    { key: 'current_version', label: 'Version', type: 'number' },
    { key: 'updated_at', label: 'Updated', render: (v) => (v ? <RelativeTime value={String(v)} /> : '') },
  ];

  return (
    <div className="wf-page">
      <PageHeader
        title="DAGs"
        subtitle="Dependency-ordered SQL jobs"
        actions={
          <button type="button" className="sk-btn sk-btn-primary" onClick={() => nav('/workflows/dags/new')}>
            New DAG
          </button>
        }
      />
      {dags.isLoading && <Spinner />}
      {dags.error && <ErrorState error={dags.error} onRetry={() => void dags.refetch()} />}
      {dags.data && rows.length === 0 && <EmptyState title="No DAGs yet" description="Create one to chain jobs together." />}
      {rows.length > 0 && <DataTable<Row> columns={columns} rows={rows} onRowClick={(r) => nav(`/workflows/dags/${r.id}`)} csvName="dags" />}
    </div>
  );
}
