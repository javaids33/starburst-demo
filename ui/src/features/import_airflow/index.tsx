import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const ImportAirflowPage = lazy(() => import('./ImportAirflowPage'));

const mod: FeatureModule = {
  id: 'import_airflow',
  title: 'Import Airflow',
  section: 'Workflows',
  parent: 'workflow_ui',
  path: 'workflows/import/airflow',
  icon: '\u21E9',
  order: 62,
  element: <ImportAirflowPage />,
};
export default mod;
