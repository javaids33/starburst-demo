import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'workflow_rbac',
  parent: 'teams',
  title: 'Workflow permissions',
  section: 'Admin',
  path: 'admin/workflow-permissions',
  icon: '\u26BF',
  order: 40,
  element: <Page />,
};
export default mod;
