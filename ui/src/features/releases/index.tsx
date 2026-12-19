import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'releases',
  title: 'Releases',
  section: 'Workflows',
  // Nested under Schedules (a release is scheduled onto the Calendar) to keep the top level within its limit.
  parent: 'schedules',
  path: 'workflows/releases',
  icon: '🚀',
  order: 36,
  element: <Page />,
};
export default mod;
