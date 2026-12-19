export interface Trigger {
  id: string;
  target_type: string;
  target_id: string;
  watch_fqn: string;
  debounce_s: number;
  last_snapshot_id: number | null;
  pending_since: string | null;
  enabled: boolean;
  owner: string | null;
  last_fired_at: string | null;
  last_run_id: string | null;
  last_error: string | null;
  created_at: string;
}

export interface TargetType {
  type: string;
  label: string;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export interface TriggerForm {
  target_type: string;
  target_id: string;
  watch_fqn: string;
  debounce_s: number;
}

export const emptyForm = (type = 'job'): TriggerForm => ({ target_type: type, target_id: '', watch_fqn: '', debounce_s: 60 });

export function validateForm(f: TriggerForm): string | null {
  if (!f.target_id.trim()) return 'Target id is required';
  if (f.watch_fqn.trim().split('.').filter(Boolean).length !== 3) return 'Watched table must be catalog.schema.table';
  if (!Number.isFinite(f.debounce_s) || f.debounce_s < 0) return 'Debounce must be zero or more seconds';
  return null;
}

export const toBody = (f: TriggerForm) => ({
  target_type: f.target_type,
  target_id: f.target_id.trim(),
  watch_fqn: f.watch_fqn.trim(),
  debounce_s: f.debounce_s,
});
