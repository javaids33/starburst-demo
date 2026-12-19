import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'resource_groups',
  title: 'Resource groups',
  section: 'Admin',
  path: 'admin/resource-groups',
  icon: '\u25A6',
  order: 30,
  element: <Page />,
};
export default mod;
