import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'pod_config_builder',
  title: 'Pod config builder',
  section: 'Data',
  path: 'data/pods/new',
  icon: '\u2699',
  element: <Page />,
  parent: 'pod_fleet_ui',
};
export default mod;
