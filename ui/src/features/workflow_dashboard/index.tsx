import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'workflow_dashboard',
  parent: 'jobs',
  title: 'Overview',
  section: 'Workflows',
  path: 'workflows',
  icon: '\u25A6',
  order: 0,
  element: <Page />,
};
export default mod;
