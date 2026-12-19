import { describe, expect, it } from 'vitest';
import { DEFAULT_FORM, cronOf, toBody, validateForm, type Policy } from '../types';

const policy: Policy = {
  id: 'p1', table_fqn: 'iceberg.demo.t', optimize_cron: '0 3 * * *', expire_cron: null, orphan_cron: '0 5 * * 0',
  retention_days: 7, enabled: true, job_ids: {}, schedule_ids: {}, owner: 'alice',
};

describe('iceberg_maintenance form helpers', () => {
  it('builds a request body, turning blank crons into null', () => {
    const body = toBody({ ...DEFAULT_FORM, table_fqn: ' Iceberg.Demo.T ', expire_cron: '   ' });
    expect(body.table_fqn).toBe('iceberg.demo.t');
    expect(body.expire_cron).toBeNull();
    expect(body.optimize_cron).toBe('0 3 * * *');
    expect(body.retention_days).toBe(7);
  });

  it('validates table shape and retention', () => {
    expect(validateForm({ ...DEFAULT_FORM, table_fqn: 'iceberg.demo' })).toMatch(/catalog.schema.table/);
    expect(validateForm({ ...DEFAULT_FORM, table_fqn: 'iceberg.demo.t', retention_days: 0 })).toMatch(/Retention/);
    expect(validateForm({ ...DEFAULT_FORM, table_fqn: 'iceberg.demo.t' })).toBeNull();
  });

  it('reads the cron of each action from a policy', () => {
    expect(cronOf(policy, 'optimize')).toBe('0 3 * * *');
    expect(cronOf(policy, 'expire')).toBeNull();
    expect(cronOf(policy, 'orphans')).toBe('0 5 * * 0');
  });
});
