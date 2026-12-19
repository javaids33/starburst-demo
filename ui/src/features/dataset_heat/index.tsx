import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'dataset_heat',
  title: 'Dataset heat',
  section: 'Observability',
  parent: 'obs_dashboard',
  path: 'observability/heat',
  icon: '♨',
  order: 25,
  element: <Page />,
};
export default mod;
