import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'workload_classifier',
  parent: 'query_history',
  title: 'Workload types',
  section: 'Insights',
  path: 'insights/workload-types',
  icon: '\u25A4',
  order: 20,
  element: <Page />,
};
export default mod;
