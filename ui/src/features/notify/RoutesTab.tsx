import { useState, type MouseEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { ConfirmDialog, DataTable, EmptyState, ErrorState, Modal, Spinner, errorMessage, pushToast, type Column } from '../../shell/components';
import { NOTIFY_KEY, useChannels, useRoutes } from './queries';
import {
  CONTACT_BLIND_TARGETS,
  ROUTE_TARGETS,
  TARGET_HINTS,
  SEVERITIES,
  describeMatch,
  emptyRouteForm,
  routeFormToInput,
  routeToForm,
  validateRouteForm,
  type Route,
  type RouteForm,
} from './model';

export default function RoutesTab() {
  const routes = useRoutes();
  const channels = useChannels();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<Route | 'new' | null>(null);
  const [form, setForm] = useState<RouteForm>(emptyRouteForm());
  const [formError, setFormError] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<Route | null>(null);

  const refresh = () => void qc.invalidateQueries({ queryKey: NOTIFY_KEY });
  const onError = (e: unknown) => pushToast(errorMessage(e), 'error');

  const save = useMutation({
    mutationFn: (input: ReturnType<typeof routeFormToInput>) =>
      editing && editing !== 'new' ? api.put<Route>(`/notify/routes/${editing.id}`, input) : api.post<Route>('/notify/routes', input),
    onSuccess: () => {
      pushToast('Route saved', 'success');
      setEditing(null);
      refresh();
    },
    onError,
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.del<unknown>(`/notify/routes/${id}`),
    onSuccess: () => {
      pushToast('Route deleted', 'success');
      setToDelete(null);
      refresh();
    },
    onError,
  });

  // Reordering swaps priorities with the neighbour; the list is ordered by priority ascending.
  const sorted = [...(routes.data?.items ?? [])].sort((a, b) => a.priority - b.priority || a.id - b.id);
  const move = useMutation({
    mutationFn: async ({ a, b }: { a: Route; b: Route }) => {
      await api.put(`/notify/routes/${a.id}`, { ...routeFormToInput(routeToForm(a)), priority: b.priority });
      await api.put(`/notify/routes/${b.id}`, { ...routeFormToInput(routeToForm(b)), priority: a.priority });
    },
    onSuccess: refresh,
    onError,
  });

  const openNew = () => {
    setForm(emptyRouteForm());
    setFormError(null);
    setEditing('new');
  };
  const openEdit = (r: Route) => {
    setForm(routeToForm(r));
    setFormError(null);
    setEditing(r);
  };
  const submit = () => {
    const err = validateRouteForm(form);
    setFormError(err);
    if (!err) save.mutate(routeFormToInput(form));
  };

  const channelName = (id: number | null) => channels.data?.items.find((c) => c.id === id)?.name ?? (id == null ? 'none' : `#${id}`);

  const columns: Column[] = [
    { key: 'priority', label: 'Priority', type: 'number', width: 80 },
    { key: 'match', label: 'Match (first match wins)', width: 360, render: (_v, row) => describeMatch((row as unknown as Route).match) },
    {
      key: 'target',
      label: 'Target',
      width: 190,
      render: (v) => {
        const t = v as Route['target'];
        return (
          <span title={TARGET_HINTS[t]}>
            {t}
            {CONTACT_BLIND_TARGETS.includes(t) && <span className="sk-muted"> (ignores oncall/support contacts)</span>}
          </span>
        );
      },
    },
    { key: 'channel_id', label: 'Channel', width: 160, render: (v) => channelName(v as number | null) },
    { key: 'throttle_minutes', label: 'Throttle (min)', type: 'number', width: 120 },
    { key: 'enabled', label: 'Enabled', width: 80, render: (v) => (v ? 'yes' : 'no') },
    {
      key: 'id',
      label: 'Actions',
      width: 260,
      render: (_v, row) => {
        const r = row as unknown as Route;
        const i = sorted.findIndex((x) => x.id === r.id);
        const up = i > 0 ? sorted[i - 1] : null;
        const down = i >= 0 && i < sorted.length - 1 ? sorted[i + 1] : null;
        const stop = (fn: () => void) => (e: MouseEvent) => {
          e.stopPropagation();
          fn();
        };
        return (
          <span className="sk-row-actions">
            <button type="button" className="sk-btn" aria-label={`Move route ${r.id} up`} disabled={!up || move.isPending} onClick={stop(() => up && move.mutate({ a: r, b: up }))}>
              Up
            </button>{' '}
            <button type="button" className="sk-btn" aria-label={`Move route ${r.id} down`} disabled={!down || move.isPending} onClick={stop(() => down && move.mutate({ a: r, b: down }))}>
              Down
            </button>{' '}
            <button type="button" className="sk-btn" onClick={stop(() => openEdit(r))}>
              Edit
            </button>{' '}
            <button type="button" className="sk-btn sk-btn-danger" onClick={stop(() => setToDelete(r))}>
              Delete
            </button>
          </span>
        );
      },
    },
  ];

  if (routes.isLoading) return <Spinner label="Loading routes" />;
  if (routes.error) return <ErrorState error={routes.error} onRetry={() => void routes.refetch()} />;

  return (
    <div>
      <div className="sk-toolbar">
        <button type="button" className="sk-btn sk-btn-primary" onClick={openNew}>
          New route
        </button>
      </div>
      {sorted.length === 0 ? (
        <EmptyState title="No routes" description="Routes decide which channel receives each alert. Without a route only fallbacks apply." />
      ) : (
        <DataTable columns={columns} rows={sorted as unknown as Record<string, unknown>[]} sortable={false} csvName="alert-routes" />
      )}

      <Modal
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={editing === 'new' ? 'New route' : `Edit route ${editing?.id ?? ''}`}
        footer={
          <button type="button" className="sk-btn sk-btn-primary" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        }
      >
        <div className="sk-stack">
          {formError && <div className="sk-error" role="alert">{formError}</div>}
          <label>
            Priority (lower runs first)
            <input className="sk-input" aria-label="Priority" value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })} />
          </label>
          <label>
            Target
            <select className="sk-input" aria-label="Target" value={form.target} onChange={(e) => setForm({ ...form, target: e.target.value as RouteForm['target'] })}>
              {ROUTE_TARGETS.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <span className="sk-muted">{TARGET_HINTS[form.target]}</span>
          </label>
          <label>
            Channel
            <select className="sk-input" aria-label="Channel" value={form.channel_id} onChange={(e) => setForm({ ...form, channel_id: e.target.value })}>
              <option value="">(none)</option>
              {(channels.data?.items ?? []).map((c) => (
                <option key={c.id} value={String(c.id)}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Throttle minutes (identical alerts inside this window are suppressed)
            <input className="sk-input" aria-label="Throttle minutes" value={form.throttle_minutes} onChange={(e) => setForm({ ...form, throttle_minutes: e.target.value })} />
          </label>
          <label>
            Match kinds (comma separated, empty = any)
            <input className="sk-input" aria-label="Kinds" value={form.kinds} onChange={(e) => setForm({ ...form, kinds: e.target.value })} />
          </label>
          <label>
            Minimum severity
            <select className="sk-input" aria-label="Minimum severity" value={form.severity_min} onChange={(e) => setForm({ ...form, severity_min: e.target.value })}>
              <option value="">(any)</option>
              {SEVERITIES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label>
            FQN prefix
            <input className="sk-input" aria-label="FQN prefix" value={form.fqn_prefix} onChange={(e) => setForm({ ...form, fqn_prefix: e.target.value })} />
          </label>
          <label>
            Tag key
            <input className="sk-input" aria-label="Tag key" value={form.tag_key} onChange={(e) => setForm({ ...form, tag_key: e.target.value })} />
          </label>
          <label>
            Tag value
            <input className="sk-input" aria-label="Tag value" value={form.tag_value} onChange={(e) => setForm({ ...form, tag_value: e.target.value })} />
          </label>
          <label>
            Team
            <input className="sk-input" aria-label="Route team" value={form.team} onChange={(e) => setForm({ ...form, team: e.target.value })} />
          </label>
          <label>
            <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> Enabled
          </label>
        </div>
      </Modal>

      <ConfirmDialog
        open={!!toDelete}
        title={`Delete route ${toDelete?.id ?? ''}?`}
        confirmText="Delete"
        danger
        onCancel={() => setToDelete(null)}
        onConfirm={() => toDelete && remove.mutate(toDelete.id)}
      />
    </div>
  );
}
