import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  ConfirmDialog, DataTable, Drawer, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, StatusBadge, describeCron, errorMessage,
  pushToast, type Column,
} from '../../shell/components';
import { FireHistory } from './FireHistory';
import { ScheduleFormModal } from './ScheduleFormModal';
import { toBody, type Page as PageOf, type Schedule, type ScheduleForm, type TargetType } from './types';

type Row = Schedule & Record<string, unknown>;

function toForm(s: Schedule): ScheduleForm {
  return {
    name: s.name, target_type: s.target_type, target_id: s.target_id, target_name: s.target_name ?? '', cron: s.cron,
    timezone: s.timezone, misfire_policy: s.misfire_policy, max_concurrent: s.max_concurrent, failure_limit: s.failure_limit,
    params: JSON.stringify(s.params ?? {}, null, 2),
  };
}

export function formatNextRun(iso: string, tz: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: tz || 'UTC', year: 'numeric', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false, timeZoneName: 'short',
    }).format(d);
  } catch {
    return d.toISOString();
  }
}

export default function SchedulesPage() {
  const qc = useQueryClient();
  const [editing, setEditing] = useState<Schedule | null>(null);
  const [creating, setCreating] = useState(false);
  const [history, setHistory] = useState<Schedule | null>(null);
  const [deleting, setDeleting] = useState<Schedule | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const list = useQuery({
    queryKey: ['schedules', 'list'],
    queryFn: () => api.get<PageOf<Schedule>>('/schedules/schedules'),
    refetchInterval: 15_000,
  });
  const targets = useQuery({ queryKey: ['schedules', 'targets'], queryFn: () => api.get<PageOf<TargetType>>('/schedules/targets') });
  const refresh = () => qc.invalidateQueries({ queryKey: ['schedules'] });
  const onError = (e: unknown) => pushToast(errorMessage(e), 'error');

  const toggle = useMutation({
    mutationFn: (s: Schedule) => api.post(`/schedules/schedules/${s.id}/${s.enabled ? 'pause' : 'resume'}`),
    onSuccess: refresh,
    onError,
  });
  const runNow = useMutation({
    mutationFn: (s: Schedule) => api.post(`/schedules/schedules/${s.id}/run-now`),
    onSuccess: () => {
      pushToast('Run started', 'success');
      refresh();
    },
    onError,
  });
  const remove = useMutation({
    mutationFn: (s: Schedule) => api.del(`/schedules/schedules/${s.id}`),
    onSuccess: () => {
      setDeleting(null);
      refresh();
    },
    onError,
  });
  const save = useMutation({
    mutationFn: (f: ScheduleForm) => {
      const body = toBody(f);
      return editing ? api.patch(`/schedules/schedules/${editing.id}`, body) : api.post('/schedules/schedules', body);
    },
    onSuccess: () => {
      setCreating(false);
      setEditing(null);
      setFormError(null);
      refresh();
    },
    onError: (e) => setFormError(errorMessage(e)),
  });

  const columns = useMemo<Column<Row>[]>(
    () => [
      {
        key: 'enabled', label: 'On', width: 50,
        render: (_v, r) => (
          <input type="checkbox" aria-label={`Enable ${r.name}`} checked={r.enabled} onChange={() => toggle.mutate(r)} onClick={(e) => e.stopPropagation()} />
        ),
      },
      { key: 'name', label: 'Name', width: 190 },
      { key: 'target_type', label: 'Target', width: 190, render: (_v, r) => `${r.target_type}: ${r.target_name ?? r.target_id}` },
      { key: 'cron', label: 'Schedule', width: 170, render: (_v, r) => <span title={r.cron}>{describeCron(r.cron, r.timezone)}</span> },
      { key: 'next_run_at', label: 'Next run', width: 200, render: (v, r) => (r.enabled && v ? <span title={formatNextRun(String(v), r.timezone)}>{formatNextRun(String(v), r.timezone)} (<RelativeTime value={String(v)} />)</span> : <span className="sk-muted">paused</span>) },
      { key: 'last_state', label: 'Last', width: 90, render: (v) => (v ? <StatusBadge state={String(v)} /> : <span className="sk-muted">never</span>) },
      { key: 'est_duration_s', label: 'Est.', type: 'duration', width: 70 },
      {
        key: 'id', label: 'Actions', width: 200,
        render: (_v, r) => (
          <span style={{ display: 'flex', gap: 4 }}>
            <button type="button" className="sk-btn" onClick={(e) => { e.stopPropagation(); runNow.mutate(r); }}>Run now</button>
            <button type="button" className="sk-btn" onClick={(e) => { e.stopPropagation(); setFormError(null); setEditing(r); }}>Edit</button>
            <button type="button" className="sk-btn" onClick={(e) => { e.stopPropagation(); setDeleting(r); }}>Delete</button>
          </span>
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
        title="Schedules"
        subtitle="Cron schedules for jobs, DAGs, materialized views, checks and replication"
        actions={
          <button type="button" className="sk-btn" disabled={tlist.length === 0} onClick={() => { setFormError(null); setCreating(true); }}>
            New schedule
          </button>
        }
      />
      {list.isLoading && <Spinner />}
      {list.error && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
      {list.data && rows.length === 0 && <EmptyState title="No schedules" description="Create a schedule to run a job, DAG, MV refresh or check on a cron." />}
      {rows.length > 0 && <DataTable<Row> columns={columns} rows={rows} onRowClick={(r) => setHistory(r)} height={480} csvName="schedules" />}
      <Drawer open={!!history} onClose={() => setHistory(null)} title={history ? `Fire history: ${history.name}` : ''} width={760}>
        {history && <FireHistory scheduleId={history.id} />}
      </Drawer>
      <ScheduleFormModal
        open={creating || !!editing}
        editing={!!editing}
        targets={tlist}
        initial={editing ? toForm(editing) : undefined}
        busy={save.isPending}
        serverError={formError}
        onClose={() => { setCreating(false); setEditing(null); }}
        onSubmit={(f) => save.mutate(f)}
      />
      <ConfirmDialog
        open={!!deleting}
        title="Delete schedule"
        body={`Delete ${deleting?.name ?? ''} and its fire history?`}
        confirmText="Delete"
        danger
        onConfirm={() => deleting && remove.mutate(deleting)}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}
