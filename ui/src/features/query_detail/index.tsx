import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'query_detail',
  title: 'Query detail',
  section: 'Insights',
  path: 'insights/queries/:id',
  icon: '\u2315',
  parent: 'query_history',
  hidden: true,
  element: <Page />,
};
export default mod;
