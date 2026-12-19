import { useEffect, useState } from 'react';
import { Modal } from '../../shell/components';
import { emptyForm, validateForm, type TargetType, type TriggerForm } from './types';

export interface TriggerFormModalProps {
  open: boolean;
  targets: TargetType[];
  busy?: boolean;
  serverError?: string | null;
  onClose: () => void;
  onSubmit: (f: TriggerForm) => void;
}

export function TriggerFormModal({ open, targets, busy, serverError, onClose, onSubmit }: TriggerFormModalProps) {
  const [f, setF] = useState<TriggerForm>(emptyForm(targets[0]?.type));
  useEffect(() => {
    if (open) setF(emptyForm(targets[0]?.type));
  }, [open, targets]);
  const set = <K extends keyof TriggerForm>(k: K, v: TriggerForm[K]) => setF((p) => ({ ...p, [k]: v }));
  const err = validateForm(f);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New event trigger"
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="sk-btn" disabled={!!err || busy} title={err ?? undefined} onClick={() => onSubmit(f)}>
            Create
          </button>
        </>
      }
    >
      <div style={{ display: 'grid', gap: 10 }}>
        <div style={{ display: 'flex', gap: 8 }}>
          <label>
            Target type
            <select className="sk-input" style={{ display: 'block' }} aria-label="Target type" value={f.target_type} onChange={(e) => set('target_type', e.target.value)}>
              {targets.map((t) => (
                <option key={t.type} value={t.type}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <label style={{ flex: 1 }}>
            Target id
            <input className="sk-input" style={{ width: '100%' }} aria-label="Target id" value={f.target_id} onChange={(e) => set('target_id', e.target.value)} />
          </label>
        </div>
        <label>
          Watched table
          <input className="sk-input sk-mono" style={{ width: '100%' }} aria-label="Watched table" placeholder="catalog.schema.table" value={f.watch_fqn} onChange={(e) => set('watch_fqn', e.target.value)} />
        </label>
        <label>
          Debounce (seconds)
          <input className="sk-input" style={{ display: 'block', width: 120 }} aria-label="Debounce" type="number" min={0} value={f.debounce_s} onChange={(e) => set('debounce_s', Math.max(0, Number(e.target.value) || 0))} />
        </label>
        {err && f.target_id && <div className="sk-muted">{err}</div>}
        {serverError && <div className="sk-error">{serverError}</div>}
      </div>
    </Modal>
  );
}
