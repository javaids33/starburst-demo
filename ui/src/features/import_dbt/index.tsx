import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const DbtImportPage = lazy(() => import('./DbtImportPage'));

const mod: FeatureModule = {
  id: 'import_dbt',
  title: 'Import dbt',
  section: 'Workflows',
  parent: 'jobs',
  path: 'workflows/import/dbt',
  icon: '\u21E9',
  order: 40,
  element: <DbtImportPage />,
};
export default mod;
