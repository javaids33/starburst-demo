import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'business_logic',
  parent: 'catalog_explorer',
  title: 'Business logic',
  section: 'Data',
  path: 'data/logic',
  icon: '\u0192',
  order: 60,
  element: <Page />,
};
export default mod;
