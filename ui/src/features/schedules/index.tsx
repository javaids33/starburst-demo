import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'schedules',
  title: 'Schedules',
  section: 'Workflows',
  path: 'workflows/schedules',
  icon: '\u23F0',
  order: 30,
  element: <Page />,
};
export default mod;
