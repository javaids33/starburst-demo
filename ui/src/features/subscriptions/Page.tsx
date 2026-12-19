import { DataTable, EmptyState, ErrorState, PageHeader, Spinner } from '../../shell/components';
import { describeSub, type Sub } from './model';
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
            { key: 'include_upstream', label: 'Scope', render: (_v, r) => describeSub(r) },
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
