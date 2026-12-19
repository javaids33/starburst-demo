import { lazy, Suspense } from 'react';
import type { FeatureModule } from '../../shell/types';
import { registerTableTab } from '../../shell/extensions';

const Page = lazy(() => import('./Page'));
const PolicyTab = lazy(() => import('./PolicyTab'));

/** Adds the "Maintenance" tab to every Iceberg table (catalog explorer embeds it). */
registerTableTab({
  id: 'iceberg_maintenance',
  label: 'Maintenance',
  order: 60,
  when: (t) => t.connector === 'iceberg',
  Component: ({ table }) => (
    <Suspense fallback={<div className="sk-muted">Loading...</div>}>
      <PolicyTab table={table} />
    </Suspense>
  ),
});

const mod: FeatureModule = {
  id: 'iceberg_maintenance',
  title: 'Maintenance',
  section: 'Data',
  parent: 'iceberg_metadata',
  path: 'data/maintenance',
  icon: '♻',
  order: 40,
  element: <Page />,
};
export default mod;
