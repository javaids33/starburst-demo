import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'cluster_overview',
  title: 'Cluster',
  section: 'Admin',
  path: 'cluster',
  icon: '\u25A3',
  order: 10,
  element: <Page />,
};
export default mod;
