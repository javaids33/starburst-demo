import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const ImportSqlPage = lazy(() => import('./ImportSqlPage'));

const mod: FeatureModule = {
  id: 'import_sql',
  title: 'Import SQL',
  section: 'Workflows',
  parent: 'workflow_ui',
  path: 'workflows/import/sql',
  icon: '\u21E5',
  order: 60,
  element: <ImportSqlPage />,
};
export default mod;
