import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import './bundle_export.css';

const Page = lazy(() => import('./Page'));

// Top-level on purpose: bundle_import_ui nests its pages under this id (parent: 'bundle_export').
const mod: FeatureModule = {
  id: 'bundle_export',
  title: 'Promotion',
  section: 'Admin',
  path: 'admin/promotion',
  icon: '\u21E7',
  order: 30,
  element: <Page />,
};
export default mod;
