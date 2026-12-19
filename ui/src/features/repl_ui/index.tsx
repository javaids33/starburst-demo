import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'repl_ui',
  title: 'Replication',
  section: 'Workflows',
  parent: 'jobs',
  path: 'workflows/replication',
  icon: '⇅',
  order: 40,
  element: <Page />,
};
export default mod;
