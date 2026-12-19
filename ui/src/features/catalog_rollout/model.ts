import type { GanttItem } from '../../shell/components';
import type { RolloutCheck, RolloutPolicy, RolloutRun, RunState } from './types';

export const ACTIVE_STATES: readonly RunState[] = ['planned', 'canary', 'promoting', 'watching'];
export const POLL_MS = 3000;
export const DEFAULT_PROBE = 'SHOW SCHEMAS FROM {catalog}';

export const DEFAULT_POLICY: RolloutPolicy = {
  probe_sql: [DEFAULT_PROBE],
  probe_interval_s: 30,
  watch_minutes: 10,
  max_error_rate: 0.05,
  max_p95_wall_ratio: 2.0,
  min_samples: 5,
};

export const PHASE_ORDER = ['planned', 'canary', 'promoting', 'watching'] as const;

export function isActive(state: string | null | undefined): boolean {
  return ACTIVE_STATES.includes(state as RunState);
}

/** Roll back is offered only while watching or after a successful watch (API rule). */
export function canRollback(state: string | null | undefined): boolean {
  return state === 'watching' || state === 'succeeded';
}

/** Abort is offered while the rollout has not finished (API rule). */
export function canAbort(state: string | null | undefined): boolean {
  return state === 'planned' || state === 'canary' || state === 'watching';
}

export function rolloutTone(state: string | null | undefined): 'success' | 'danger' | 'warn' | 'info' | 'muted' {
  switch (state) {
    case 'succeeded':
      return 'success';
    case 'rolled_back':
    case 'failed':
      return 'danger';
    case 'aborted':
      return 'warn';
    case 'planned':
    case 'canary':
    case 'promoting':
    case 'watching':
      return 'info';
    default:
      return 'muted';
  }
}

/** Parse the probe textarea: one statement per non-empty line; empty input falls back to the default probe. */
export function parseProbes(text: string): string[] {
  const lines = text
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
  return lines.length > 0 ? lines : [DEFAULT_PROBE];
}

/** Table of validation messages for the thresholds step (empty array = valid). */
export function validatePolicy(p: RolloutPolicy): string[] {
  const errs: string[] = [];
  if (!(p.probe_interval_s > 0)) errs.push('Probe interval must be greater than 0 seconds.');
  if (!(p.watch_minutes >= 0)) errs.push('Watch window cannot be negative.');
  if (!(p.max_error_rate >= 0 && p.max_error_rate <= 1)) errs.push('Max error rate must be between 0 and 1.');
  if (!(p.max_p95_wall_ratio > 0)) errs.push('Max p95 ratio must be greater than 0.');
  if (!(Number.isInteger(p.min_samples) && p.min_samples >= 0)) errs.push('Min samples must be a whole number >= 0.');
  return errs;
}

/**
 * Only the properties the operator actually changed are sent: the server keeps every other live
 * property. Secret fields are left out unless a new non-empty value is typed.
 */
export function changedProperties(
  original: Record<string, unknown>,
  edited: Record<string, string>,
  secretKeys: ReadonlySet<string>,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(edited)) {
    if (secretKeys.has(k)) {
      if (v !== '') out[k] = v;
      continue;
    }
    const before = original[k] == null ? '' : String(original[k]);
    if (v !== before) out[k] = v;
  }
  return out;
}

/** One Gantt bar per phase: from its first check to the next phase (or to finish / now). */
export function phaseItems(run: Pick<RolloutRun, 'checks' | 'finished_at' | 'state' | 'phase_started_at'>): GanttItem[] {
  const checks = run.checks ?? [];
  const phases: { phase: string; start: number; end: number }[] = [];
  for (const c of checks) {
    const t = Date.parse(c.ts);
    const last = phases[phases.length - 1];
    if (last && last.phase === c.phase) {
      last.end = Math.max(last.end, t);
    } else {
      if (last) last.end = Math.max(last.end, t);
      phases.push({ phase: c.phase, start: t, end: t });
    }
  }
  const finished = run.finished_at ? Date.parse(run.finished_at) : null;
  return phases.map((p, i) => {
    const isLast = i === phases.length - 1;
    const endMs = isLast ? (finished ?? (isActive(run.state) ? null : p.end)) : p.end;
    return {
      id: `${p.phase}-${i}`,
      label: p.phase,
      start: p.start,
      end: endMs,
      state: isLast ? run.state : 'succeeded',
    };
  });
}

export type ChartRow = { t: string; ts: number; error_rate: number | null; p95_wall_s: number | null; ok: boolean };

/** One row per check (time ordered) for the error-rate and p95 charts. */
export function chartRows(checks: RolloutCheck[]): ChartRow[] {
  return checks.map((c) => ({
    t: new Date(c.ts).toLocaleTimeString(),
    ts: Date.parse(c.ts),
    error_rate: c.error_rate,
    p95_wall_s: c.p95_wall_s,
    ok: c.ok,
  }));
}

/**
 * The API does not expose the baseline p95 the engine compares against, so the p95 breach line is
 * approximated as max_p95_wall_ratio x the first watching-phase p95 sample. Returns null when there is none.
 */
export function approxP95Breach(checks: RolloutCheck[], ratio: number): number | null {
  const first = checks.find((c) => c.phase === 'watching' && c.p95_wall_s != null);
  if (!first || first.p95_wall_s == null || first.p95_wall_s <= 0) return null;
  return first.p95_wall_s * ratio;
}

export function policyOf(run: Pick<RolloutRun, 'policy'>): RolloutPolicy {
  return { ...DEFAULT_POLICY, ...run.policy } as RolloutPolicy;
}
