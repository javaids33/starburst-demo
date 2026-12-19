export type FireState = 'fired' | 'skipped' | 'succeeded' | 'failed' | 'cancelled';

export interface Schedule {
  id: string;
  name: string;
  target_type: string;
  target_id: string;
  target_name: string | null;
  params: Record<string, unknown>;
  cron: string;
  timezone: string;
  enabled: boolean;
  misfire_policy: 'skip' | 'run_once';
  max_concurrent: number;
  failure_limit: number;
  consecutive_failures: number;
  next_run_at: string | null;
  last_run_at: string | null;
  owner: string | null;
  est_duration_s: number | null;
  last_state?: FireState | null;
}

export interface Fire {
  id: string;
  schedule_id: string;
  scheduled_for: string;
  fired_at: string;
  target_run_id: string | null;
  state: FireState;
  reason: string | null;
  finished_at: string | null;
  duration_s: number | null;
}

export interface TargetType {
  type: string;
  label: string;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export interface ScheduleForm {
  name: string;
  target_type: string;
  target_id: string;
  target_name: string;
  cron: string;
  timezone: string;
  misfire_policy: 'skip' | 'run_once';
  max_concurrent: number;
  failure_limit: number;
  params: string;
}

export const emptyForm = (type = 'job'): ScheduleForm => ({
  name: '',
  target_type: type,
  target_id: '',
  target_name: '',
  cron: '0 * * * *',
  timezone: 'UTC',
  misfire_policy: 'skip',
  max_concurrent: 1,
  failure_limit: 5,
  params: '{}',
});

/** Validate the form; returns an error message or null. Params must be a JSON object. */
export function validateForm(f: ScheduleForm): string | null {
  if (!f.target_type) return 'Choose a target type';
  if (!f.target_id.trim()) return 'Target id is required';
  if (f.cron.trim().split(/\s+/).length !== 5) return 'Cron must have 5 fields';
  try {
    const p = JSON.parse(f.params || '{}');
    if (p === null || typeof p !== 'object' || Array.isArray(p)) return 'Params must be a JSON object';
  } catch {
    return 'Params is not valid JSON';
  }
  return null;
}

export function toBody(f: ScheduleForm) {
  return {
    name: f.name.trim() || undefined,
    target_type: f.target_type,
    target_id: f.target_id.trim(),
    target_name: f.target_name.trim() || undefined,
    cron: f.cron.trim(),
    timezone: f.timezone.trim() || 'UTC',
    misfire_policy: f.misfire_policy,
    max_concurrent: f.max_concurrent,
    failure_limit: f.failure_limit,
    params: JSON.parse(f.params || '{}') as Record<string, unknown>,
  };
}
