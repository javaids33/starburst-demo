import { lazy, Suspense } from 'react';
import { registerTableTab, type TableCtx } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));
const TableUsageTab = lazy(() => import('./TableUsageTab'));

registerTableTab({
  id: 'usage',
  label: 'Usage',
  order: 40,
  Component: ({ table }: { table: TableCtx }) => (
    <Suspense fallback={null}>
      <TableUsageTab table={table} />
    </Suspense>
  ),
});

const mod: FeatureModule = {
  id: 'usage',
  title: 'Usage',
  section: 'Insights',
  path: 'insights/usage',
  icon: '\u2593',
  order: 20,
  element: <Page />,
};
export default mod;
