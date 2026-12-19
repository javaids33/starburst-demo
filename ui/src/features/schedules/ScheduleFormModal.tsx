import { useEffect, useState } from 'react';
import { CronInput, Modal } from '../../shell/components';
import { emptyForm, validateForm, type ScheduleForm, type TargetType } from './types';

export interface ScheduleFormModalProps {
  open: boolean;
  targets: TargetType[];
  initial?: ScheduleForm;
  editing: boolean;
  busy?: boolean;
  serverError?: string | null;
  onClose: () => void;
  onSubmit: (f: ScheduleForm) => void;
}

export function ScheduleFormModal({ open, targets, initial, editing, busy, serverError, onClose, onSubmit }: ScheduleFormModalProps) {
  const [f, setF] = useState<ScheduleForm>(initial ?? emptyForm(targets[0]?.type));
  useEffect(() => {
    if (open) setF(initial ?? emptyForm(targets[0]?.type));
  }, [open, initial, targets]);
  const set = <K extends keyof ScheduleForm>(k: K, v: ScheduleForm[K]) => setF((p) => ({ ...p, [k]: v }));
  const err = validateForm(f);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={editing ? 'Edit schedule' : 'New schedule'}
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="sk-btn" disabled={!!err || busy} title={err ?? undefined} onClick={() => onSubmit(f)}>
            {editing ? 'Save' : 'Create'}
          </button>
        </>
      }
    >
      <div style={{ display: 'grid', gap: 10 }}>
        <label>
          Name (optional)
          <input className="sk-input" style={{ width: '100%' }} value={f.name} onChange={(e) => set('name', e.target.value)} placeholder="job:nightly-load" />
        </label>
        <div style={{ display: 'flex', gap: 8 }}>
          <label>
            Target type
            <select className="sk-input" style={{ display: 'block' }} aria-label="Target type" value={f.target_type} disabled={editing} onChange={(e) => set('target_type', e.target.value)}>
              {targets.map((t) => (
                <option key={t.type} value={t.type}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <label style={{ flex: 1 }}>
            Target id
            <input className="sk-input" style={{ width: '100%' }} aria-label="Target id" value={f.target_id} disabled={editing} onChange={(e) => set('target_id', e.target.value)} />
          </label>
          <label style={{ flex: 1 }}>
            Target name
            <input className="sk-input" style={{ width: '100%' }} aria-label="Target name" value={f.target_name} onChange={(e) => set('target_name', e.target.value)} />
          </label>
        </div>
        <div>
          Cron
          <CronInput value={f.cron} onChange={(v) => set('cron', v)} timezone={f.timezone} />
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <label>
            Timezone
            <input className="sk-input" style={{ display: 'block' }} aria-label="Timezone" value={f.timezone} onChange={(e) => set('timezone', e.target.value)} />
          </label>
          <label>
            Misfire policy
            <select className="sk-input" style={{ display: 'block' }} aria-label="Misfire policy" value={f.misfire_policy} onChange={(e) => set('misfire_policy', e.target.value as ScheduleForm['misfire_policy'])}>
              <option value="skip">Skip missed runs</option>
              <option value="run_once">Run once to catch up</option>
            </select>
          </label>
          <label>
            Max concurrent
            <input className="sk-input" style={{ display: 'block', width: 90 }} type="number" min={1} value={f.max_concurrent} onChange={(e) => set('max_concurrent', Math.max(1, Number(e.target.value) || 1))} />
          </label>
          <label>
            Pause after failures
            <input className="sk-input" style={{ display: 'block', width: 90 }} type="number" min={0} value={f.failure_limit} onChange={(e) => set('failure_limit', Math.max(0, Number(e.target.value) || 0))} />
          </label>
        </div>
        <label>
          Params (JSON)
          <textarea className="sk-input sk-mono" style={{ width: '100%', minHeight: 60 }} aria-label="Params" value={f.params} onChange={(e) => set('params', e.target.value)} />
        </label>
        {err && f.target_id && <div className="sk-muted">{err}</div>}
        {serverError && <div className="sk-error">{serverError}</div>}
      </div>
    </Modal>
  );
}
