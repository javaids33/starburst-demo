import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import './catalog_as_code.css';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'catalog_as_code',
  title: 'Catalog as code',
  section: 'Admin',
  // Nested under Promotion (both version catalog state as files) to keep the top level within its limit.
  parent: 'bundle_export',
  path: 'admin/catalog-code',
  icon: '⎇',
  order: 35,
  element: <Page />,
};
export default mod;
