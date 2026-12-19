import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'workload_impact',
  title: 'Workload health',
  section: 'Observability',
  parent: 'incidents',
  path: 'observability/workload-health',
  icon: '\u25D4',
  order: 30,
  element: <Page />,
};
export default mod;
