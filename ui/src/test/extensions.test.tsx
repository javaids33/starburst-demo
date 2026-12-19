import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import {
  collectSessionProperties, getEditorActions, getFeaturePanels, getTableBadges, getTableTabs, getTopbarItems,
  getCompletionSources, registerCompletionSource, registerEditorAction, registerFeaturePanel, registerSessionProvider,
  registerTableBadge, registerTableTab, registerTopbarItem, resetExtensions, TableExtensionsView,
} from '../shell/extensions';

const t = { catalog: 'iceberg', schema: 's', table: 't' };
beforeEach(resetExtensions);

describe('extensions', () => {
  it('table tabs filter by when() and sort by order; ids are idempotent', () => {
    const C = () => <div>tab</div>;
    registerTableTab({ id: 'b', label: 'B', order: 2, Component: C });
    registerTableTab({ id: 'a', label: 'A', order: 1, Component: C });
    registerTableTab({ id: 'pg', label: 'PG', when: (x) => x.connector === 'postgresql', Component: C });
    registerTableTab({ id: 'a', label: 'A2', order: 1, Component: C });
    expect(getTableTabs({ ...t, connector: 'iceberg' }).map((x) => x.label)).toEqual(['A2', 'B']);
    expect(getTableTabs({ ...t, connector: 'postgresql' }).map((x) => x.id)).toContain('pg');
  });

  it('other registries', () => {
    registerTableBadge({ id: 'b', Component: () => null });
    registerEditorAction({ id: 'e', label: 'E', run: () => {} });
    registerTopbarItem({ id: 'z', order: 2, Component: () => null });
    registerTopbarItem({ id: 'y', order: 1, Component: () => null });
    registerCompletionSource({ id: 'c', provide: async () => [] });
    registerFeaturePanel('table.sidebar', { id: 'p', Component: () => null });
    expect(getTableBadges()).toHaveLength(1);
    expect(getEditorActions()[0].label).toBe('E');
    expect(getTopbarItems().map((i) => i.id)).toEqual(['y', 'z']);
    expect(getCompletionSources()).toHaveLength(1);
    expect(getFeaturePanels('table.sidebar')).toHaveLength(1);
    expect(getFeaturePanels('query.detail')).toEqual([]);
  });

  it('session providers merge and a failing provider is ignored', () => {
    registerSessionProvider('a', () => ({ x: '1', y: '1' }));
    registerSessionProvider('bad', () => {
      throw new Error('no');
    });
    registerSessionProvider('b', () => ({ y: '2' }));
    expect(collectSessionProperties()).toEqual({ x: '1', y: '2' });
  });

  it('TableExtensionsView renders badges and the first tab', () => {
    registerTableBadge({ id: 'bd', Component: ({ table }) => <span>badge {table.table}</span> });
    registerTableTab({ id: 'one', label: 'One', Component: () => <div>body one</div> });
    registerTableTab({ id: 'two', label: 'Two', order: 200, Component: () => <div>body two</div> });
    render(<TableExtensionsView table={t} connector="iceberg" />);
    expect(screen.getByText('badge t')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'One' })).toBeInTheDocument();
    expect(screen.getByText('body one')).toBeInTheDocument();
  });
});
