import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'catalog_rollout',
  title: 'Catalog rollouts',
  section: 'Admin',
  path: 'admin/rollouts',
  icon: '\u21BB',
  order: 45,
  // Nested under Catalog admin so the top level stays within MAX_TOP_LEVEL (25).
  parent: 'catalogs_admin',
  element: <Page />,
};
export default mod;
