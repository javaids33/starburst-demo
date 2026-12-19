import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'catalogs_admin',
  title: 'Catalog admin',
  section: 'Admin',
  path: 'admin/catalogs/*',
  icon: '\u2699',
  order: 20,
  element: <Page />,
};
export default mod;
