import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'query_history',
  title: 'Query history',
  section: 'Insights',
  path: 'insights/queries',
  icon: '\u2261',
  order: 10,
  element: <Page />,
};
export default mod;
