import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  ConfirmDialog,
  DataTable,
  EmptyState,
  ErrorState,
  Modal,
  Spinner,
  errorMessage,
  pushToast,
  type Column,
} from '../../shell/components';
import { NOTIFY_KEY, useChannels } from './queries';
import {
  CHANNEL_TYPES,
  channelFormToInput,
  emptyChannelForm,
  validateChannelForm,
  type Channel,
  type ChannelForm,
} from './model';

const toForm = (c: Channel): ChannelForm => ({
  name: c.name,
  team: c.team ?? '',
  type: c.type,
  enabled: c.enabled,
  url_env: c.config?.url_env ?? '',
  url: c.config?.url ?? '',
  recipients: (c.config?.recipients ?? []).join(', '),
});

export default function ChannelsTab() {
  const channels = useChannels();
  const qc = useQueryClient();
  // editing: null = closed, 'new' = create, a Channel = edit that channel
  const [editing, setEditing] = useState<Channel | 'new' | null>(null);
  const [form, setForm] = useState<ChannelForm>(emptyChannelForm());
  const [formError, setFormError] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<Channel | null>(null);

  const refresh = () => void qc.invalidateQueries({ queryKey: NOTIFY_KEY });
  const onError = (e: unknown) => pushToast(errorMessage(e), 'error');

  const save = useMutation({
    mutationFn: () => {
      const input = channelFormToInput(form);
      return editing && editing !== 'new'
        ? api.put<Channel>(`/notify/channels/${editing.id}`, input)
        : api.post<Channel>('/notify/channels', input);
    },
    onSuccess: () => {
      pushToast('Channel saved', 'success');
      setEditing(null);
      refresh();
    },
    onError,
  });

  const test = useMutation({
    mutationFn: (id: number) => api.post<unknown>(`/notify/channels/${id}/test`),
    onSuccess: (res) => pushToast(`Test sent: ${JSON.stringify(res ?? {})}`, 'info', 8000),
    onError,
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.del<unknown>(`/notify/channels/${id}`),
    onSuccess: () => {
      pushToast('Channel deleted', 'success');
      setToDelete(null);
      refresh();
    },
    onError,
  });

  const openNew = () => {
    setForm(emptyChannelForm());
    setFormError(null);
    setEditing('new');
  };
  const openEdit = (c: Channel) => {
    setForm(toForm(c));
    setFormError(null);
    setEditing(c);
  };
  const submit = () => {
    const err = validateChannelForm(form);
    setFormError(err);
    if (!err) save.mutate();
  };

  const columns: Column[] = [
    { key: 'name', label: 'Name', width: 180 },
    { key: 'team', label: 'Team', width: 140, render: (v) => (v == null ? <span className="sk-muted">none</span> : String(v)) },
    { key: 'type', label: 'Type', width: 90 },
    { key: 'enabled', label: 'Enabled', width: 80, render: (v) => (v ? 'yes' : 'no') },
    { key: 'auto', label: 'Auto', width: 70, render: (v) => (v ? 'yes' : 'no') },
    { key: 'config', label: 'Recipients', width: 220, render: (_v, row) => ((row as unknown as Channel).config?.recipients ?? []).join(', ') },
    {
      key: 'id',
      label: 'Actions',
      width: 230,
      render: (_v, row) => {
        const c = row as unknown as Channel;
        return (
          <span className="sk-row-actions">
            <button type="button" className="sk-btn" onClick={(e) => { e.stopPropagation(); openEdit(c); }}>
              Edit
            </button>{' '}
            <button type="button" className="sk-btn" disabled={test.isPending} onClick={(e) => { e.stopPropagation(); test.mutate(c.id); }}>
              Test
            </button>{' '}
            <button type="button" className="sk-btn sk-btn-danger" onClick={(e) => { e.stopPropagation(); setToDelete(c); }}>
              Delete
            </button>
          </span>
        );
      },
    },
  ];

  if (channels.isLoading) return <Spinner label="Loading channels" />;
  if (channels.error) return <ErrorState error={channels.error} onRetry={() => void channels.refetch()} />;
  const rows = channels.data?.items ?? [];

  return (
    <div>
      <div className="sk-toolbar">
        <button type="button" className="sk-btn sk-btn-primary" onClick={openNew}>
          New channel
        </button>
      </div>
      {rows.length === 0 ? (
        <EmptyState title="No channels" description="Add a Slack, webhook, email or inbox channel to deliver alerts." />
      ) : (
        <DataTable columns={columns} rows={rows as unknown as Record<string, unknown>[]} sortable csvName="alert-channels" />
      )}

      <Modal
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={editing === 'new' ? 'New channel' : `Edit ${editing?.name ?? ''}`}
        footer={
          <button type="button" className="sk-btn sk-btn-primary" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        }
      >
        <div className="sk-stack">
          {formError && <div className="sk-error" role="alert">{formError}</div>}
          <label>
            Name
            <input className="sk-input" aria-label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </label>
          <label>
            Team (optional)
            <input className="sk-input" aria-label="Team" value={form.team} onChange={(e) => setForm({ ...form, team: e.target.value })} />
          </label>
          <label>
            Type
            <select className="sk-input" aria-label="Type" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value as ChannelForm['type'] })}>
              {CHANNEL_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <label>
            URL env var (preferred; keeps secrets out of Trino Console)
            <input className="sk-input" aria-label="URL env var" value={form.url_env} onChange={(e) => setForm({ ...form, url_env: e.target.value })} />
          </label>
          <label>
            URL (literal; host must be on the webhook allowlist)
            <input className="sk-input" aria-label="URL" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} />
          </label>
          <label>
            Recipients (comma separated; emails or users)
            <input className="sk-input" aria-label="Recipients" value={form.recipients} onChange={(e) => setForm({ ...form, recipients: e.target.value })} />
          </label>
          <label>
            <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> Enabled
          </label>
        </div>
      </Modal>

      <ConfirmDialog
        open={!!toDelete}
        title={`Delete channel ${toDelete?.name ?? ''}?`}
        body="Routes that point at this channel will stop delivering."
        confirmText="Delete"
        danger
        onCancel={() => setToDelete(null)}
        onConfirm={() => toDelete && remove.mutate(toDelete.id)}
      />
    </div>
  );
}
