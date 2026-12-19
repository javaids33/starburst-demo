import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'teams',
  title: 'Teams',
  section: 'Admin',
  path: 'admin/teams',
  icon: '\u25A6',
  order: 10,
  element: <Page />,
};
export default mod;
