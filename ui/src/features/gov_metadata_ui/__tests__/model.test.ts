import { describe, expect, it } from 'vitest';
import {
  childNodes,
  childRequests,
  contactPatch,
  distinctKeys,
  draftFromContacts,
  isHttpUrl,
  isInherited,
  nodeFromRow,
  pendingFor,
  rootNodes,
  sortByConfidence,
  summarizeDecisions,
  type TreeNode,
} from '../model';
import type { InventoryRow, Suggestion } from '../types';

const row = (over: Partial<InventoryRow> & { fqn: string; level: InventoryRow['level'] }): InventoryRow => ({
  catalog: over.fqn.split('.')[0],
  schema_name: null,
  table_name: null,
  column_name: null,
  data_type: null,
  trino_comment: null,
  last_seen_at: null,
  dropped: false,
  ...over,
});

const INV: InventoryRow[] = [
  row({ fqn: 'iceberg', level: 'catalog' }),
  row({ fqn: 'pg', level: 'catalog' }),
  row({ fqn: 'iceberg.demo', level: 'schema', schema_name: 'demo' }),
  row({ fqn: 'iceberg.other', level: 'schema', schema_name: 'other' }),
  row({ fqn: 'iceberg.demo.t', level: 'table', schema_name: 'demo', table_name: 't' }),
  row({ fqn: 'iceberg.demo.v', level: 'view', schema_name: 'demo', table_name: 'v' }),
  row({ fqn: 'iceberg.demo.t.id', level: 'column', schema_name: 'demo', table_name: 't', column_name: 'id', data_type: 'bigint' }),
  row({ fqn: 'iceberg.demo.t.name', level: 'column', schema_name: 'demo', table_name: 't', column_name: 'name', data_type: 'varchar' }),
  row({ fqn: 'iceberg.other.x', level: 'table', schema_name: 'other', table_name: 'x' }),
];

const node = (over: Partial<TreeNode> & { id: string; kind: TreeNode['kind'] }): TreeNode => ({
  label: over.id.split('.').pop() ?? over.id,
  catalog: over.id.split('.')[0],
  schema: null,
  table: null,
  dropped: false,
  ...over,
});

describe('tree model', () => {
  it('roots are catalogs only, sorted by name', () => {
    expect(rootNodes(INV).map((n) => n.id)).toEqual(['iceberg', 'pg']);
  });

  it('node labels are the last fqn segment and keep schema/table names', () => {
    const n = nodeFromRow(INV[6]);
    expect(n).toMatchObject({ id: 'iceberg.demo.t.id', kind: 'column', label: 'id', schema: 'demo', table: 't' });
  });

  it('catalog children are its schemas only', () => {
    const cat = node({ id: 'iceberg', kind: 'catalog' });
    expect(childRequests(cat)).toEqual([{ level: 'schema', catalog: 'iceberg' }]);
    expect(childNodes(cat, INV).map((n) => n.id)).toEqual(['iceberg.demo', 'iceberg.other']);
  });

  it('schema children are tables and views of that schema only', () => {
    const sch = node({ id: 'iceberg.demo', kind: 'schema', schema: 'demo' });
    expect(childRequests(sch).map((r) => r.level)).toEqual(['table', 'view']);
    expect(childNodes(sch, INV).map((n) => n.id)).toEqual(['iceberg.demo.t', 'iceberg.demo.v']);
  });

  it('table children are its columns, and columns are leaves', () => {
    const t = node({ id: 'iceberg.demo.t', kind: 'table', schema: 'demo', table: 't' });
    expect(childNodes(t, INV).map((n) => n.id)).toEqual(['iceberg.demo.t.id', 'iceberg.demo.t.name']);
    expect(childRequests(node({ id: 'iceberg.demo.t.id', kind: 'column' }))).toEqual([]);
  });

  it('children de-duplicate repeated rows', () => {
    const sch = node({ id: 'iceberg.demo', kind: 'schema', schema: 'demo' });
    expect(childNodes(sch, [...INV, INV[4]]).map((n) => n.id)).toEqual(['iceberg.demo.t', 'iceberg.demo.v']);
  });
});

describe('contact helpers', () => {
  const own = { owner: 'alice', team: null, oncall: null, support_channel: null };

  it('patch contains only changed fields', () => {
    expect(contactPatch(own, { owner: 'carol', team: '', oncall: '', support_channel: '' })).toEqual({ owner: 'carol' });
  });

  it('an emptied stored value is sent as null (clear)', () => {
    expect(contactPatch(own, { owner: '', team: '', oncall: '', support_channel: '' })).toEqual({ owner: null });
  });

  it('no change gives an empty patch', () => {
    expect(contactPatch(own, draftFromContacts(own))).toEqual({});
    expect(contactPatch(undefined, draftFromContacts(undefined))).toEqual({});
  });

  it('whitespace-only edits are ignored', () => {
    expect(contactPatch(own, { owner: '  alice ', team: '  ', oncall: '', support_channel: '' })).toEqual({});
  });

  it('recognises http(s) support channels only', () => {
    expect(isHttpUrl('https://chat.example.com/room')).toBe(true);
    expect(isHttpUrl('HTTP://x.example')).toBe(true);
    expect(isHttpUrl('#oncall-data')).toBe(false);
    expect(isHttpUrl('javascript:alert(1)')).toBe(false);
    expect(isHttpUrl(null)).toBe(false);
  });

  it('inheritance is any source other than the object itself', () => {
    expect(isInherited('iceberg.demo.t', 'iceberg.demo')).toBe(true);
    expect(isInherited('iceberg.demo.t', 'iceberg.demo.t')).toBe(false);
    expect(isInherited('iceberg.demo.t', undefined)).toBe(false);
  });
});

describe('suggestion helpers', () => {
  const s = (id: number, over: Partial<Suggestion> = {}): Suggestion => ({
    id,
    fqn: 'iceberg.demo.t',
    field: 'owner',
    value: 'alice',
    source: 'inferred',
    confidence: 0.5,
    rationale: null,
    status: 'pending',
    created_at: '2026-01-01T00:00:00Z',
    ...over,
  });

  it('sorts by confidence desc, then newest id', () => {
    const out = sortByConfidence([s(1, { confidence: 0.2 }), s(2, { confidence: 0.9 }), s(3, { confidence: 0.9 })]);
    expect(out.map((x) => x.id)).toEqual([3, 2, 1]);
  });

  it('filters pending suggestions by object', () => {
    const items = [s(1), s(2, { fqn: 'iceberg.demo.u' })];
    expect(pendingFor('iceberg.demo.t', items).map((x) => x.id)).toEqual([1]);
  });

  it('summarises bulk outcomes: not-applied accepts and failures', () => {
    const out = summarizeDecisions([
      { status: 'fulfilled', value: { applied: true } },
      { status: 'fulfilled', value: { applied: false } },
      { status: 'rejected', reason: new Error('boom') },
      { status: 'fulfilled', value: {} },
    ]);
    expect(out).toEqual({ decided: 3, notApplied: 1, failed: 1 });
  });

  it('lists distinct tag keys sorted', () => {
    expect(distinctKeys([{ key: 'tier' }, { key: 'domain' }, { key: 'tier' }])).toEqual(['domain', 'tier']);
  });
});
