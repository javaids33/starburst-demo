import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'calendar',
  title: 'Calendar',
  section: 'Workflows',
  parent: 'schedules',
  path: 'workflows/calendar',
  icon: '\uD83D\uDCC5',
  order: 35,
  element: <Page />,
};
export default mod;
