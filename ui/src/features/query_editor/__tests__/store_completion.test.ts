import { beforeEach, describe, expect, it, vi } from 'vitest';
import { loadTabs, saveTabs, TABS_KEY, newTab } from '../store';

describe('tab persistence', () => {
  beforeEach(() => localStorage.clear());
  it('round-trips tabs through localStorage', () => {
    const a = newTab({ sql: 'select 1' });
    const b = newTab({ sql: 'select 2', catalog: 'tpch' });
    saveTabs({ tabs: [a, b], active: b.id });
    expect(localStorage.getItem(TABS_KEY)).toContain('select 2');
    const s = loadTabs();
    expect(s.tabs.map((t) => t.sql)).toEqual(['select 1', 'select 2']);
    expect(s.active).toBe(b.id);
  });
  it('falls back to one empty tab on garbage', () => {
    localStorage.setItem(TABS_KEY, '{nope');
    expect(loadTabs().tabs).toHaveLength(1);
  });
});

vi.mock('../metadata', () => ({
  listCatalogs: async () => ['tpch', 'iceberg'],
  listSchemas: async (c: string) => (c === 'tpch' ? ['tiny', 'sf1'] : []),
  listTables: async (c: string, s: string) => (c === 'tpch' && s === 'tiny' ? ['nation', 'orders'] : []),
  listColumns: async () => [{ name: 'n_name', type: 'varchar' }],
  listFunctions: async () => ['abs'],
}));

describe('local completion', () => {
  it("'FROM tpch.tiny.' suggests nation", async () => {
    const { localSuggest } = await import('../completion');
    const sql = 'SELECT * FROM tpch.tiny.';
    const out = await localSuggest(sql, sql.length, {});
    expect(out.map((s) => s.label)).toContain('nation');
    expect(out.every((s) => s.kind === 'table')).toBe(true);
  });
  it('after FROM suggests catalogs', async () => {
    const { localSuggest } = await import('../completion');
    const sql = 'SELECT * FROM ';
    const out = await localSuggest(sql, sql.length, {});
    expect(out.map((s) => s.label)).toEqual(expect.arrayContaining(['tpch', 'iceberg']));
  });
  it('alias. suggests that table columns', async () => {
    const { localSuggest } = await import('../completion');
    const sql = 'SELECT n. FROM tpch.tiny.nation n';
    const out = await localSuggest(sql, 'SELECT n.'.length, {});
    expect(out.map((s) => s.label)).toEqual(['n_name']);
  });
  it('catalog. suggests schemas', async () => {
    const { localSuggest } = await import('../completion');
    const sql = 'SELECT * FROM tpch.';
    const out = await localSuggest(sql, sql.length, {});
    expect(out.map((s) => s.label)).toEqual(['tiny', 'sf1']);
  });
});
