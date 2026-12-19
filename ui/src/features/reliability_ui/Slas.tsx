import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { api } from '../../shell/api';
import { ConfirmDialog, DataTable, Drawer, StatusBadge, pushToast, errorMessage, type Column } from '../../shell/components';
import { useSlaStatus, useSlas, type Sla } from './api';
import { QState } from './ui';

const blank = { fqn: '', kind: 'max_age', deadline_time: '06:00', tz: 'UTC', max_age_minutes: '60', grace_minutes: '0', owner: '', enabled: true };

export function Slas({ prefill }: { prefill?: string }) {
  const qc = useQueryClient();
  const slas = useSlas();
  const status = useSlaStatus();
  const [edit, setEdit] = useState<Sla | 'new' | null>(null);
  const [f, setF] = useState({ ...blank });
  const [del, setDel] = useState<Sla | null>(null);

  useEffect(() => {
    if (prefill) {
      setF({ ...blank, fqn: prefill });
      setEdit('new');
    }
  }, [prefill]);

  const open = (s: Sla | 'new') => {
    setEdit(s);
    if (s === 'new') setF({ ...blank });
    else
      setF({
        fqn: s.fqn,
        kind: s.kind,
        deadline_time: (s.deadline_time ?? '06:00').slice(0, 5),
        tz: s.tz,
        max_age_minutes: String(s.max_age_minutes ?? ''),
        grace_minutes: String(s.grace_minutes),
        owner: s.owner ?? '',
        enabled: s.enabled,
      });
  };
  const body = () => ({
    fqn: f.fqn.trim().toLowerCase(),
    kind: f.kind,
    tz: f.tz,
    grace_minutes: Number(f.grace_minutes) || 0,
    owner: f.owner || null,
    enabled: f.enabled,
    ...(f.kind === 'daily_by' ? { deadline_time: f.deadline_time } : { max_age_minutes: Number(f.max_age_minutes) }),
  });
  const save = useMutation({
    mutationFn: () => (edit && edit !== 'new' ? api.put(`/freshness_sla/slas/${edit.id}`, body()) : api.post('/freshness_sla/slas', body())),
    onSuccess: () => {
      pushToast('SLA saved', 'success');
      setEdit(null);
      void qc.invalidateQueries({ queryKey: ['reliability'] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const remove = useMutation({
    mutationFn: (s: Sla) => api.del(`/freshness_sla/slas/${s.id}`),
    onSuccess: () => {
      setDel(null);
      void qc.invalidateQueries({ queryKey: ['reliability'] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const stBy = new Map((status.data?.items ?? []).map((s) => [s.fqn, s]));
  const rows = (slas.data?.items ?? []).map((s) => ({ ...s, state: stBy.get(s.fqn)?.state ?? 'unknown', last_updated_at: stBy.get(s.fqn)?.last_updated_at }));
  const cols: Column<(typeof rows)[number]>[] = [
    { key: 'fqn', label: 'Table', width: 300 },
    { key: 'state', label: 'State', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'kind', label: 'Kind', width: 90 },
    { key: 'deadline_time', label: 'Deadline', width: 90 },
    { key: 'tz', label: 'TZ', width: 130 },
    { key: 'max_age_minutes', label: 'Max age (min)', type: 'number', width: 110 },
    { key: 'last_updated_at', label: 'Last updated', type: 'time', width: 140 },
  ];
  const set = (k: string, v: string | boolean) => setF({ ...f, [k]: v });

  return (
    <div>
      <div className="sk-row" style={{ marginBottom: 8 }}>
        <button className="sk-btn" onClick={() => open('new')}>
          Add SLA
        </button>
      </div>
      <QState q={slas} empty="No SLAs defined" isEmpty={!rows.length}>
        <DataTable columns={cols} rows={rows} height={360} csvName="slas" onRowClick={(r) => open(r)} />
      </QState>
      <Drawer
        open={edit != null}
        onClose={() => setEdit(null)}
        title={edit === 'new' ? 'Add SLA' : 'Edit SLA'}
        footer={
          <div className="sk-row">
            {edit && edit !== 'new' && (
              <button className="sk-btn" onClick={() => setDel(edit)}>
                Delete
              </button>
            )}
            <button className="sk-btn" disabled={save.isPending || !f.fqn} onClick={() => save.mutate()}>
              Save
            </button>
          </div>
        }
      >
        <div style={{ display: 'grid', gap: 8 }}>
          <label>
            Table <input className="sk-input" aria-label="SLA table" value={f.fqn} onChange={(e) => set('fqn', e.target.value)} placeholder="catalog.schema.table" />
          </label>
          <label>
            Kind{' '}
            <select className="sk-input" aria-label="SLA kind" value={f.kind} onChange={(e) => set('kind', e.target.value)}>
              <option value="max_age">max_age</option>
              <option value="daily_by">daily_by</option>
            </select>
          </label>
          {f.kind === 'daily_by' ? (
            <label>
              Deadline <input className="sk-input" type="time" aria-label="Deadline" value={f.deadline_time} onChange={(e) => set('deadline_time', e.target.value)} />
            </label>
          ) : (
            <label>
              Max age (minutes) <input className="sk-input" type="number" aria-label="Max age" value={f.max_age_minutes} onChange={(e) => set('max_age_minutes', e.target.value)} />
            </label>
          )}
          <label>
            Timezone <input className="sk-input" aria-label="Timezone" value={f.tz} onChange={(e) => set('tz', e.target.value)} />
          </label>
          <label>
            Grace (minutes) <input className="sk-input" type="number" value={f.grace_minutes} onChange={(e) => set('grace_minutes', e.target.value)} />
          </label>
          <label>
            Owner <input className="sk-input" value={f.owner} onChange={(e) => set('owner', e.target.value)} />
          </label>
          <label>
            <input type="checkbox" checked={f.enabled} onChange={(e) => set('enabled', e.target.checked)} /> Enabled
          </label>
        </div>
      </Drawer>
      <ConfirmDialog
        open={del != null}
        title="Delete SLA"
        body={del?.fqn}
        confirmText="Delete"
        danger
        onConfirm={() => del && remove.mutate(del)}
        onCancel={() => setDel(null)}
      />
    </div>
  );
}
