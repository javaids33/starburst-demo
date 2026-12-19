import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import './bundle_tools.css';

const Page = lazy(() => import('./Page'));

// Nested under the Promotion (bundle_export) entry in the nav, next to Import.
const mod: FeatureModule = {
  id: 'bundle_tools',
  title: 'Diff',
  section: 'Admin',
  parent: 'bundle_export',
  path: 'admin/promotion/diff',
  icon: '\u2261',
  order: 32,
  element: <Page />,
};
export default mod;
