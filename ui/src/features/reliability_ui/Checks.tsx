import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { api } from '../../shell/api';
import { DataTable, Modal, MonacoSql, Sparkline, StatusBadge, errorMessage, pushToast, type Column } from '../../shell/components';
import { useCheckRuns, useChecks, type Check } from './api';
import { CHECK_KINDS, KIND_FIELDS, OPS, buildCheckBody, checkSparkValues, type CheckKind } from './lib';
import { QState } from './ui';

function History({ id, last }: { id: number; last?: string | null }) {
  const runs = useCheckRuns(id);
  const items = runs.data?.items ?? [];
  if (!items.length) return last ? <StatusBadge state={last} /> : <span className="sk-muted">no runs</span>;
  return (
    <span title={items.map((r) => r.status).join(', ')}>
      <Sparkline values={checkSparkValues(items)} width={80} height={18} />
    </span>
  );
}

export function Checks({ prefill }: { prefill?: string }) {
  const qc = useQueryClient();
  const [fqnFilter, setFqnFilter] = useState('');
  const checks = useChecks(fqnFilter || undefined);
  const [open, setOpen] = useState(false);
  const [fqn, setFqn] = useState('');
  const [name, setName] = useState('');
  const [kind, setKind] = useState<CheckKind>('row_count_min');
  const [values, setValues] = useState<Record<string, string>>({});
  const [sql, setSql] = useState('SELECT count(*) > 0 FROM ');
  const [severity, setSeverity] = useState('warning');
  const [cron, setCron] = useState('');
  const [onWrite, setOnWrite] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (prefill) {
      setFqn(prefill);
      setName(`${prefill.split('.').pop()} check`);
      setOpen(true);
    }
  }, [prefill]);

  const create = useMutation({
    mutationFn: (b: Record<string, unknown>) => api.post('/quality_checks/checks', b),
    onSuccess: () => {
      pushToast('Check created', 'success');
      setOpen(false);
      void qc.invalidateQueries({ queryKey: ['reliability'] });
    },
    onError: (e) => setErr(errorMessage(e)),
  });
  const run = useMutation({
    mutationFn: (id: number) => api.post<{ status?: string; message?: string }>(`/quality_checks/checks/${id}/run`),
    onSuccess: (r) => {
      pushToast(`Check ${r?.status ?? 'ran'}`, r?.status === 'pass' ? 'success' : 'warn');
      void qc.invalidateQueries({ queryKey: ['reliability'] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const submit = () => {
    const r = buildCheckBody({ fqn, name, kind, values, sql, severity, cron, trigger_on_write: onWrite });
    if (r.error || !r.body) return setErr(r.error ?? 'invalid');
    setErr(null);
    create.mutate(r.body);
  };

  const rows = (checks.data?.items ?? []) as (Check & Record<string, unknown>)[];
  const cols: Column<Check & Record<string, unknown>>[] = [
    { key: 'fqn', label: 'Table', width: 280 },
    { key: 'name', label: 'Name', width: 180 },
    { key: 'kind', label: 'Kind', width: 130 },
    { key: 'severity', label: 'Severity', width: 80, render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'cron', label: 'Schedule', width: 110 },
    { key: 'id', label: 'History', width: 110, render: (v, r) => <History id={Number(v)} last={r.last_status} /> },
    {
      key: 'run',
      label: '',
      width: 90,
      render: (_v, r) => (
        <button className="sk-btn" onClick={(e) => { e.stopPropagation(); run.mutate(r.id); }}>
          Run now
        </button>
      ),
    },
  ];

  return (
    <div>
      <div className="sk-row" style={{ marginBottom: 8, gap: 8 }}>
        <input className="sk-input" placeholder="Filter by table" aria-label="Filter by table" value={fqnFilter} onChange={(e) => setFqnFilter(e.target.value.trim().toLowerCase())} />
        <button className="sk-btn" onClick={() => setOpen(true)}>
          Add check
        </button>
      </div>
      <QState q={checks} empty="No checks defined" isEmpty={!rows.length}>
        <DataTable columns={cols} rows={rows} height={360} csvName="checks" />
      </QState>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Add check"
        width={620}
        footer={
          <button className="sk-btn" disabled={create.isPending} onClick={submit}>
            Create
          </button>
        }
      >
        <div style={{ display: 'grid', gap: 8 }}>
          <label>
            Table <input className="sk-input" aria-label="Check table" value={fqn} onChange={(e) => setFqn(e.target.value)} placeholder="catalog.schema.table" />
          </label>
          <label>
            Name <input className="sk-input" aria-label="Check name" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label>
            Kind{' '}
            <select className="sk-input" aria-label="Check kind" value={kind} onChange={(e) => setKind(e.target.value as CheckKind)}>
              {CHECK_KINDS.map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
          </label>
          {KIND_FIELDS[kind].map((fld) => (
            <label key={fld.key}>
              {fld.label}{' '}
              {fld.kind === 'op' ? (
                <select className="sk-input" aria-label={fld.label} value={values[fld.key] ?? ''} onChange={(e) => setValues({ ...values, [fld.key]: e.target.value })}>
                  <option value="">select</option>
                  {OPS.map((o) => (
                    <option key={o}>{o}</option>
                  ))}
                </select>
              ) : (
                <input className="sk-input" aria-label={fld.label} value={values[fld.key] ?? ''} onChange={(e) => setValues({ ...values, [fld.key]: e.target.value })} />
              )}
            </label>
          ))}
          {(kind === 'custom_sql' || kind === 'scalar_threshold') && <MonacoSql value={sql} onChange={setSql} height={140} />}
          <label>
            Severity{' '}
            <select className="sk-input" value={severity} onChange={(e) => setSeverity(e.target.value)}>
              <option>info</option>
              <option>warning</option>
              <option>critical</option>
            </select>
          </label>
          <label>
            Cron (optional) <input className="sk-input" aria-label="Cron" value={cron} onChange={(e) => setCron(e.target.value)} placeholder="0 * * * *" />
          </label>
          <label>
            <input type="checkbox" checked={onWrite} onChange={(e) => setOnWrite(e.target.checked)} /> Run on write
          </label>
          {err && <div role="alert" style={{ color: 'var(--danger)' }}>{err}</div>}
        </div>
      </Modal>
    </div>
  );
}
