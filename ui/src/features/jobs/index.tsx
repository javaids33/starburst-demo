import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const JobsPage = lazy(() => import('./JobsPage'));

const mod: FeatureModule = {
  id: 'jobs',
  title: 'Jobs',
  section: 'Workflows',
  path: 'workflows/jobs/*',
  icon: '\u2699',
  order: 10,
  element: <JobsPage />,
};
export default mod;
