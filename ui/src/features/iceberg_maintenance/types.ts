export type MaintenanceAction = 'optimize' | 'expire' | 'orphans';

export const ACTION_LABEL: Record<MaintenanceAction, string> = {
  optimize: 'Optimize',
  expire: 'Expire snapshots',
  orphans: 'Remove orphan files',
};

export const ACTIONS: MaintenanceAction[] = ['optimize', 'expire', 'orphans'];

export interface Policy {
  id: string;
  table_fqn: string;
  optimize_cron: string | null;
  expire_cron: string | null;
  orphan_cron: string | null;
  retention_days: number;
  enabled: boolean;
  job_ids: Partial<Record<MaintenanceAction, string>>;
  schedule_ids: Partial<Record<MaintenanceAction, string>>;
  owner: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface PolicyForm {
  table_fqn: string;
  /** null-like (empty string) = no schedule for that action */
  optimize_cron: string;
  expire_cron: string;
  orphan_cron: string;
  retention_days: number;
  enabled: boolean;
}

export interface PolicyBody {
  table_fqn: string;
  optimize_cron: string | null;
  expire_cron: string | null;
  orphan_cron: string | null;
  retention_days: number;
  enabled: boolean;
}

export interface MaintenanceResult {
  id: number;
  policy_id: string;
  table_fqn: string;
  action: MaintenanceAction;
  run_id: string | null;
  result: {
    state?: string;
    error?: string | null;
    counts?: Record<string, unknown>;
    finished_at?: string | null;
  };
  ts: string;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export const DEFAULT_FORM: PolicyForm = {
  table_fqn: '',
  optimize_cron: '0 3 * * *',
  expire_cron: '0 4 * * *',
  orphan_cron: '0 5 * * 0',
  retention_days: 7,
  enabled: true,
};

export function cronOf(p: Policy, action: MaintenanceAction): string | null {
  return action === 'optimize' ? p.optimize_cron : action === 'expire' ? p.expire_cron : p.orphan_cron;
}

export function toForm(p: Policy): PolicyForm {
  return {
    table_fqn: p.table_fqn,
    optimize_cron: p.optimize_cron ?? '',
    expire_cron: p.expire_cron ?? '',
    orphan_cron: p.orphan_cron ?? '',
    retention_days: p.retention_days,
    enabled: p.enabled,
  };
}

const TABLE_RE = /^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$/;

/** Returns an error message, or null when the form can be sent. Server-side validation is authoritative. */
export function validateForm(f: PolicyForm): string | null {
  if (!TABLE_RE.test(f.table_fqn.trim())) return 'Table must be catalog.schema.table';
  if (!Number.isInteger(f.retention_days) || f.retention_days < 1) return 'Retention must be a whole number of days, 1 or more';
  return null;
}

const blankToNull = (s: string): string | null => (s.trim() === '' ? null : s.trim());

export function toBody(f: PolicyForm): PolicyBody {
  return {
    table_fqn: f.table_fqn.trim().toLowerCase(),
    optimize_cron: blankToNull(f.optimize_cron),
    expire_cron: blankToNull(f.expire_cron),
    orphan_cron: blankToNull(f.orphan_cron),
    retention_days: f.retention_days,
    enabled: f.enabled,
  };
}
