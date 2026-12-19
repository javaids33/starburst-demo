import { lazy, Suspense } from 'react';
import { registerTableTab, type TableCtx } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));
const TableStorageTab = lazy(() => import('./TableStorageTab'));

registerTableTab({
  id: 'storage_growth',
  label: 'Storage',
  order: 50,
  when: (t) => t.connector === 'iceberg',
  Component: ({ table }: { table: TableCtx }) => (
    <Suspense fallback={null}>
      <TableStorageTab table={table} />
    </Suspense>
  ),
});

const mod: FeatureModule = {
  id: 'storage_growth',
  title: 'Storage growth',
  section: 'Observability',
  parent: 'obs_dashboard',
  path: 'observability/storage',
  icon: '\u25A4',
  order: 30,
  element: <Page />,
};
export default mod;
