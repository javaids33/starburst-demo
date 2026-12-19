import { lazy, Suspense } from 'react';
import type { FeatureModule } from '../../shell/types';
import { registerTableTab } from '../../shell/extensions';

const Page = lazy(() => import('./Page'));
const IcebergPanel = lazy(() => import('./IcebergPanel'));

/** Adds the "Iceberg" tab to every table on the Iceberg connector (catalog explorer embeds it). */
registerTableTab({
  id: 'iceberg',
  label: 'Iceberg',
  order: 50,
  when: (t) => t.connector === 'iceberg',
  Component: ({ table }) => (
    <Suspense fallback={<div className="sk-muted">Loading...</div>}>
      <IcebergPanel table={table} />
    </Suspense>
  ),
});

const mod: FeatureModule = {
  id: 'iceberg_metadata',
  title: 'Iceberg metadata',
  section: 'Data',
  path: 'data/iceberg',
  icon: '\u2744',
  order: 40,
  element: <Page />,
};
export default mod;
