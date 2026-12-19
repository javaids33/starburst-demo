import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  ConfirmDialog, DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, errorMessage, pushToast, type Column,
} from '../../shell/components';
import { TriggerFormModal } from './TriggerFormModal';
import { toBody, type Page as PageOf, type TargetType, type Trigger, type TriggerForm } from './types';

type Row = Trigger & Record<string, unknown>;

export default function EventTriggersPage() {
  const qc = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<Trigger | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const list = useQuery({
    queryKey: ['event_triggers', 'list'],
    queryFn: () => api.get<PageOf<Trigger>>('/event_triggers/triggers'),
    refetchInterval: 15_000,
  });
  const targets = useQuery({ queryKey: ['event_triggers', 'targets'], queryFn: () => api.get<PageOf<TargetType>>('/event_triggers/targets') });
  const refresh = () => qc.invalidateQueries({ queryKey: ['event_triggers'] });
  const onError = (e: unknown) => pushToast(errorMessage(e), 'error');

  const toggle = useMutation({
    mutationFn: (t: Trigger) => api.patch(`/event_triggers/triggers/${t.id}`, { enabled: !t.enabled }),
    onSuccess: refresh,
    onError,
  });
  const remove = useMutation({
    mutationFn: (t: Trigger) => api.del(`/event_triggers/triggers/${t.id}`),
    onSuccess: () => {
      setDeleting(null);
      refresh();
    },
    onError,
  });
  const create = useMutation({
    mutationFn: (f: TriggerForm) => api.post('/event_triggers/triggers', toBody(f)),
    onSuccess: () => {
      setCreating(false);
      setFormError(null);
      refresh();
    },
    onError: (e) => setFormError(errorMessage(e)),
  });

  const columns = useMemo<Column<Row>[]>(
    () => [
      {
        key: 'enabled', label: 'On', width: 60,
        render: (_v, r) => <input type="checkbox" aria-label={`Enable ${r.watch_fqn}`} checked={r.enabled} onChange={() => toggle.mutate(r)} />,
      },
      { key: 'watch_fqn', label: 'Watched table', width: 280 },
      { key: 'target_type', label: 'Runs', width: 240, render: (_v, r) => `${r.target_type}: ${r.target_id}` },
      { key: 'debounce_s', label: 'Debounce', type: 'duration', width: 90 },
      { key: 'pending_since', label: 'Pending', width: 110, render: (v) => (v ? <RelativeTime value={v as string} /> : <span className="sk-muted">idle</span>) },
      { key: 'last_fired_at', label: 'Last fired', width: 110, render: (v) => (v ? <RelativeTime value={v as string} /> : <span className="sk-muted">never</span>) },
      { key: 'last_error', label: 'Error', width: 220, render: (v) => (v ? <span className="sk-error">{String(v)}</span> : '') },
      {
        key: 'id', label: 'Actions', width: 90,
        render: (_v, r) => (
          <button type="button" className="sk-btn" onClick={() => setDeleting(r)}>
            Delete
          </button>
        ),
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const tlist = targets.data?.items ?? [];
  const rows = (list.data?.items ?? []) as Row[];
  return (
    <div>
      <PageHeader
        title="Event triggers"
        subtitle="Run a job, DAG or materialized view refresh when an upstream Iceberg table changes"
        actions={
          <button type="button" className="sk-btn" disabled={tlist.length === 0} onClick={() => { setFormError(null); setCreating(true); }}>
            New trigger
          </button>
        }
      />
      {list.isLoading && <Spinner />}
      {list.error && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
      {list.data && rows.length === 0 && <EmptyState title="No event triggers" description="Create a trigger to run work as soon as a watched table receives new data." />}
      {rows.length > 0 && <DataTable<Row> columns={columns} rows={rows} height={420} csvName="event_triggers" />}
      <TriggerFormModal open={creating} targets={tlist} busy={create.isPending} serverError={formError} onClose={() => setCreating(false)} onSubmit={(f) => create.mutate(f)} />
      <ConfirmDialog
        open={!!deleting}
        title="Delete trigger"
        body={deleting ? `Stop watching ${deleting.watch_fqn}?` : ''}
        confirmText="Delete"
        danger
        onConfirm={() => deleting && remove.mutate(deleting)}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}
