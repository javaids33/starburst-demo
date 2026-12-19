import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const TemplatesPage = lazy(() => import('./TemplatesPage'));

const mod: FeatureModule = {
  id: 'workflow_templates',
  title: 'Templates',
  section: 'Workflows',
  parent: 'jobs',
  path: 'workflows/templates',
  icon: '\u2726',
  order: 20,
  element: <TemplatesPage />,
};
export default mod;
