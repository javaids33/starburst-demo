import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const DagsPage = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'workflow_ui',
  title: 'DAGs',
  section: 'Workflows',
  path: 'workflows/dags/*',
  icon: '⑂',
  order: 20,
  element: <DagsPage />,
};
export default mod;
