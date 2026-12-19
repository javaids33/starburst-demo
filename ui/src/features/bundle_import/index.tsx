import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import './bundle_import.css';

const Page = lazy(() => import('./Page'));

// Nested under the Promotion (bundle_export) entry in the nav.
const mod: FeatureModule = {
  id: 'bundle_import',
  title: 'Import',
  section: 'Admin',
  parent: 'bundle_export',
  path: 'admin/promotion/import',
  icon: '\u21E9',
  order: 31,
  element: <Page />,
};
export default mod;
