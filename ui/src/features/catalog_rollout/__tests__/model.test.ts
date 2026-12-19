import { describe, expect, it } from 'vitest';
import {
  formatCountdown,
  shortReason,
  versionsLabel,
  watchRemainingS,
  DEFAULT_POLICY,
  approxP95Breach,
  canAbort,
  canRollback,
  changedProperties,
  isActive,
  parseProbes,
  phaseItems,
  validatePolicy,
} from '../model';
import type { RolloutCheck } from '../types';

const check = (over: Partial<RolloutCheck>): RolloutCheck => ({
  ts: '2026-01-01T00:00:00Z', phase: 'watching', probe_sql: null, ok: true, wall_ms: 100, error: null,
  error_rate: 0, p95_wall_s: 1, ...over,
});

describe('catalog_rollout model', () => {
  it('treats planned, canary, promoting and watching as active', () => {
    for (const s of ['planned', 'canary', 'promoting', 'watching']) expect(isActive(s)).toBe(true);
    for (const s of ['succeeded', 'rolled_back', 'failed', 'aborted']) expect(isActive(s)).toBe(false);
  });

  it('offers rollback only while watching or after success, abort while unfinished', () => {
    expect(canRollback('watching')).toBe(true);
    expect(canRollback('succeeded')).toBe(true);
    expect(canRollback('canary')).toBe(false);
    expect(canRollback('rolled_back')).toBe(false);
    expect(canAbort('planned')).toBe(true);
    expect(canAbort('watching')).toBe(true);
    expect(canAbort('succeeded')).toBe(false);
  });

  it('parses probes one per line and falls back to the default probe', () => {
    expect(parseProbes('  SELECT 1 \n\n SHOW SCHEMAS FROM {catalog}\n')).toEqual(['SELECT 1', 'SHOW SCHEMAS FROM {catalog}']);
    expect(parseProbes('   \n ')).toEqual([DEFAULT_POLICY.probe_sql[0]]);
  });

  it('validates thresholds', () => {
    expect(validatePolicy(DEFAULT_POLICY)).toEqual([]);
    expect(validatePolicy({ ...DEFAULT_POLICY, max_error_rate: 1.5 })).toHaveLength(1);
    expect(validatePolicy({ ...DEFAULT_POLICY, probe_interval_s: 0 })).toHaveLength(1);
    expect(validatePolicy({ ...DEFAULT_POLICY, min_samples: 2.5 })).toHaveLength(1);
    expect(validatePolicy({ ...DEFAULT_POLICY, max_p95_wall_ratio: Number.NaN })).toHaveLength(1);
  });

  it('sends only changed properties and keeps blank secrets', () => {
    const original = { 'connection-url': 'jdbc:a', 'connection-user': 'bob', 'connection-password': '****', port: 5432 };
    const edited = { 'connection-url': 'jdbc:a', 'connection-user': 'alice', 'connection-password': '', port: '5432' };
    expect(changedProperties(original, edited, new Set(['connection-password']))).toEqual({ 'connection-user': 'alice' });
    expect(changedProperties(original, { ...edited, 'connection-password': 'new' }, new Set(['connection-password']))).toEqual({
      'connection-user': 'alice',
      'connection-password': 'new',
    });
  });

  it('builds one Gantt bar per phase in order', () => {
    const items = phaseItems({
      state: 'succeeded',
      finished_at: '2026-01-01T00:10:00Z',
      phase_started_at: '2026-01-01T00:00:00Z',
      checks: [
        check({ ts: '2026-01-01T00:00:00Z', phase: 'canary' }),
        check({ ts: '2026-01-01T00:00:05Z', phase: 'canary' }),
        check({ ts: '2026-01-01T00:01:00Z', phase: 'promoting' }),
        check({ ts: '2026-01-01T00:02:00Z', phase: 'watching' }),
        check({ ts: '2026-01-01T00:03:00Z', phase: 'watching' }),
      ],
    });
    expect(items.map((i) => i.label)).toEqual(['canary', 'promoting', 'watching']);
    expect(items[0].end).toBe(Date.parse('2026-01-01T00:01:00Z'));
    expect(items[2].end).toBe(Date.parse('2026-01-01T00:10:00Z'));
    expect(items[2].state).toBe('succeeded');
  });

  it('approximates the p95 breach line from the first watch sample', () => {
    expect(approxP95Breach([check({ phase: 'canary', p95_wall_s: 9 })], 2)).toBeNull();
    expect(approxP95Breach([check({ p95_wall_s: 1.5 }), check({ p95_wall_s: 3 })], 2)).toBe(3);
  });
});

describe('rollout display helpers', () => {
  it('trims a Trino config dump to the first error', () => {
    const raw =
      'promotion failed (previous version restored): update failed ... Configuration errors:\n\n 1) Error: Invalid configuration property connection-url: must not be null (for class BaseJdbcConfig.connectionUrl)\n\n1 error\n====== Full classname legend: ======';
    expect(shortReason(raw)).toBe(
      'promotion failed (previous version restored): Invalid configuration property connection-url: must not be null',
    );
    expect(shortReason('canary probes failed')).toBe('canary probes failed');
    expect(shortReason(null)).toBe('');
  });

  it('labels versions and the watch countdown', () => {
    expect(versionsLabel({ from_version: 1, to_version: null })).toBe('v1 to not created');
    expect(versionsLabel({ from_version: 1, to_version: 2 })).toBe('v1 to v2');
    const run = { state: 'watching', phase_started_at: '2026-01-01T00:00:00Z', policy: { watch_minutes: 2 } } as never;
    expect(watchRemainingS(run, Date.parse('2026-01-01T00:00:30Z'))).toBe(90);
    expect(watchRemainingS({ ...(run as object), state: 'succeeded' } as never, 0)).toBeNull();
    expect(formatCountdown(90)).toBe('1m 30s');
  });
});
