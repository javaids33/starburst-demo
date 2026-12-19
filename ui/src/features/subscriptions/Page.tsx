import { DataTable, EmptyState, ErrorState, PageHeader, Spinner } from '../../shell/components';
import { Link } from 'react-router-dom';
import { describeState, describeSub, type Sub } from './model';
import { useMySubs, useUnsubscribe } from './queries';

export default function Page() {
  const q = useMySubs();
  const unsubscribe = useUnsubscribe();
  const rows = q.data?.items ?? [];

  return (
    <div>
      <PageHeader
        title="My subscriptions"
        subtitle="Tables you follow. You are notified when they, or anything upstream of them, fail."
      />
      {q.isLoading && <Spinner label="Loading subscriptions" />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {!q.isLoading && !q.error && rows.length === 0 && (
        <EmptyState
          title="No subscriptions"
          description="Open a table in the catalog explorer and press Subscribe."
        />
      )}
      {rows.length > 0 && (
        <DataTable<Sub & Record<string, unknown>>
          csvName="subscriptions"
          rows={rows as (Sub & Record<string, unknown>)[]}
          columns={[
            { key: 'subject_fqn', label: 'Subject' },
            { key: 'subscriber', label: 'Subscriber' },
            {
              key: 'state',
              label: 'Status',
              render: (_v, r) => (
                <span style={{ color: r.state && r.state !== 'ok' ? 'var(--danger, #c62828)' : undefined }}>
                  {r.incident ? (
                    <Link to={`/observability/incidents?id=${r.incident.id}`}>{describeState(r)}</Link>
                  ) : (
                    describeState(r)
                  )}
                </span>
              ),
            },
            {
              key: 'last_notified_at',
              label: 'Last notified',
              render: (_v, r) =>
                r.last_notified_at ? (
                  <Link to={`/observability/incidents?id=${r.last_incident_id}`}>
                    {new Date(r.last_notified_at).toLocaleString()}
                  </Link>
                ) : (
                  'never'
                ),
            },
            {
              key: 'include_upstream',
              label: 'Scope',
              render: (_v, r) => <span style={{ whiteSpace: 'normal', minWidth: 280, display: 'inline-block' }}>{describeSub(r)}</span>,
            },
            {
              key: 'id',
              label: '',
              render: (_v, r) => (
                <button type="button" className="sk-btn" onClick={() => unsubscribe.mutate(r.id)}>
                  Unsubscribe
                </button>
              ),
            },
          ]}
        />
      )}
    </div>
  );
}
