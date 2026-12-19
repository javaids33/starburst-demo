import { lazy } from 'react';
import { registerFeaturePanel } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { MvGroupPanel } from './panel';

const Page = lazy(() => import('./Page'));

registerFeaturePanel('mv.detail', { id: 'mv_groups.panel', Component: MvGroupPanel });

const mod: FeatureModule = {
  id: 'mv_groups',
  title: 'MV groups',
  section: 'Workflows',
  path: 'workflows/mv-groups',
  icon: '\u29C9',
  order: 41,
  parent: 'managed_mv',
  element: <Page />,
};
export default mod;
