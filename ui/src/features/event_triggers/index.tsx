import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'event_triggers',
  title: 'Event triggers',
  section: 'Workflows',
  parent: 'schedules',
  path: 'workflows/triggers',
  icon: '\u26A1',
  order: 40,
  element: <Page />,
};
export default mod;
