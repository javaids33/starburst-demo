import { describe, expect, it } from 'vitest';
import { DEFAULT_POD, effectiveAlias, generateBody, isChecked, newDraft, parseFqn, toggleColumn, TENANT_RE } from '../lib';
import mod from '../index';

describe('pod_config_builder lib', () => {
  it('parses three-part fqns only', () => {
    expect(parseFqn('iceberg.demo.t')).toEqual({ catalog: 'iceberg', schema: 'demo', table: 't' });
    expect(parseFqn('iceberg.demo')).toBeNull();
    expect(parseFqn('iceberg..t')).toBeNull();
  });

  it('validates tenants like the API', () => {
    expect(TENANT_RE.test('team-alpha')).toBe(true);
    expect(TENANT_RE.test('Team')).toBe(false);
    expect(TENANT_RE.test('1abc')).toBe(false);
  });

  it('defaults the alias to the table name', () => {
    const d = newDraft('iceberg.demo.t');
    expect(effectiveAlias(d)).toBe('t');
    expect(effectiveAlias({ ...d, alias: ' trips ' })).toBe('trips');
  });

  it('builds a minimal request body for the default table', () => {
    const r = generateBody('team-alpha', [newDraft('iceberg.demo.t')], 3, 'yaml');
    expect(r).toEqual({ body: { tenant: 'team-alpha', tables: [{ schema: 'demo', table: 't' }], refresh_seconds: 3, format: 'yaml', target: 'starkey', mode: 'read-only', environment: 'dev' } });
  });

  it('includes alias, columns and filter only when set', () => {
    const d = { ...newDraft('iceberg.demo.t'), alias: 'trips', columns: ['id'], filter: " city <> 'CHI' " };
    const r = generateBody('team-alpha', [d], 5, 'compose');
    expect(r).toEqual({
      body: {
        tenant: 'team-alpha',
        tables: [{ schema: 'demo', table: 't', alias: 'trips', columns: ['id'], filter: "city <> 'CHI'" }],
        refresh_seconds: 5,
        format: 'compose',
        target: 'starkey',
        mode: 'read-only',
        environment: 'dev',
      },
    });
  });

  it('builds read-write STARKEY options and validates required fields', () => {
    const pod = { ...DEFAULT_POD, mode: 'read-write' as const, ownedNamespaces: 'ns_a, ns_b', s3Buckets: 'lake', compaction: false };
    const r = generateBody('team-alpha', [newDraft('iceberg.demo.t')], 3, 'helm', pod);
    expect(r).toMatchObject({
      body: {
        mode: 'read-write',
        owned_namespaces: ['ns_a', 'ns_b'],
        s3_buckets: ['lake'],
        iceberg: { compaction: false, snapshot_expiry: true },
      },
    });
    const t = [newDraft('iceberg.demo.t')];
    expect('error' in generateBody('team-alpha', t, 3, 'yaml', { ...pod, ownedNamespaces: '' })).toBe(true);
    expect('error' in generateBody('team-alpha', t, 3, 'yaml', { ...pod, s3Buckets: '' })).toBe(true);
    expect('error' in generateBody('team-alpha', t, 3, 'yaml', { ...pod, environment: 'prod' })).toBe(true);
  });

  it('reports the first problem instead of building a body', () => {
    expect('error' in generateBody('Bad Name', [newDraft('iceberg.demo.t')], 3, 'yaml')).toBe(true);
    expect('error' in generateBody('team-alpha', [newDraft('')], 3, 'yaml')).toBe(true);
    expect('error' in generateBody('team-alpha', [newDraft('postgres.public.x')], 3, 'yaml')).toBe(true);
    expect('error' in generateBody('team-alpha', [{ ...newDraft('iceberg.demo.t'), columns: [] }], 3, 'yaml')).toBe(true);
    expect('error' in generateBody('team-alpha', [newDraft('iceberg.demo.t')], 0, 'yaml')).toBe(true);
    expect('error' in generateBody('team-alpha', [], 3, 'yaml')).toBe(true);
  });

  it('toggles columns from "all" to an explicit list and back', () => {
    const all = ['id', 'city', 'ts'];
    const without = toggleColumn(null, all, 'city');
    expect(without).toEqual(['id', 'ts']);
    expect(isChecked(without, 'city')).toBe(false);
    expect(toggleColumn(without, all, 'city')).toBeNull();
  });

  it('registers the Data page under the pod fleet parent', () => {
    expect(mod.id).toBe('pod_config_builder');
    expect(mod.section).toBe('Data');
    expect(mod.path).toBe('data/pods/new');
    expect(mod.parent).toBe('pod_fleet_ui');
  });
});
