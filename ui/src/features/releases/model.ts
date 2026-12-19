import type { Tone } from '../../shell/components';
import type { Release, ReleaseState, Risk, StepStatus } from './types';

export function stateTone(s: string): Tone {
  switch (s) {
    case 'applied': return 'success';
    case 'failed': return 'danger';
    case 'applying': return 'info';
    case 'scheduled': return 'info';
    case 'approved': return 'warn';
    case 'rolled_back': return 'muted';
    default: return 'muted';
  }
}

export function riskTone(r: Risk | string | null | undefined): Tone {
  switch (r) {
    case 'critical': return 'danger';
    case 'high': return 'danger';
    case 'medium': return 'warn';
    case 'low': return 'success';
    default: return 'muted';
  }
}

export function stepTone(s: StepStatus | string): Tone {
  switch (s) {
    case 'ok': return 'success';
    case 'failed':
    case 'rollback_failed': return 'danger';
    case 'running': return 'info';
    case 'rolled_back': return 'warn';
    default: return 'muted';
  }
}

export const label = (s: string) => s.replace(/_/g, ' ');

export type Action = 'plan' | 'approve' | 'schedule' | 'unschedule' | 'apply' | 'rollback' | 'delete';

/** What the viewer may do in a state. `admin` actions need can_admin (the API enforces it as well). */
export function actionsFor(state: ReleaseState, errors: number): { action: Action; admin: boolean; primary?: boolean }[] {
  switch (state) {
    case 'draft': return [{ action: 'plan', admin: false, primary: true }, { action: 'delete', admin: false }];
    case 'planned':
      return [
        { action: 'approve', admin: true, primary: errors === 0 },
        { action: 'plan', admin: false, primary: errors > 0 },
        { action: 'delete', admin: false },
      ];
    case 'approved':
      return [{ action: 'schedule', admin: true, primary: true }, { action: 'apply', admin: true }, { action: 'plan', admin: false }, { action: 'delete', admin: false }];
    case 'scheduled': return [{ action: 'unschedule', admin: true }, { action: 'apply', admin: true }];
    case 'applied': return [{ action: 'rollback', admin: true }];
    case 'failed': return [{ action: 'apply', admin: true, primary: true }, { action: 'rollback', admin: true }];
    default: return [];
  }
}

/** Tomorrow 06:00 UTC as the value of a datetime-local input. */
export function defaultWindow(now: Date = new Date()): string {
  const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1, 6, 0, 0));
  return d.toISOString().slice(0, 16);
}

/** datetime-local value (read as UTC) -> ISO string. */
export function windowToIso(v: string): string {
  return `${v.length === 16 ? v + ':00' : v}Z`;
}

export function fmtUtc(v: string | null | undefined): string {
  if (!v) return '-';
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
}

export function isBusy(r: Pick<Release, 'state'> | undefined): boolean {
  return r?.state === 'applying';
}

export function diffLineClass(line: string): 'add' | 'del' | 'hunk' | 'ctx' {
  if (line.startsWith('+++') || line.startsWith('---') || line.startsWith('@@')) return 'hunk';
  if (line.startsWith('+')) return 'add';
  if (line.startsWith('-')) return 'del';
  return 'ctx';
}

export function kindLabel(kind: string): string {
  return label(kind);
}
