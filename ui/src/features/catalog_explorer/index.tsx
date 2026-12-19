import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'catalog_explorer',
  title: 'Catalogs',
  section: 'Data',
  path: 'catalogs/*',
  icon: '\u25A4',
  order: 10,
  element: <Page />,
};
export default mod;
