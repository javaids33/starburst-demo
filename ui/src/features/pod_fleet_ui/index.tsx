import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'pod_fleet_ui',
  title: 'Pods',
  section: 'Data',
  path: 'data/pods',
  icon: '\u25A3',
  element: <Page />,
};
export default mod;
