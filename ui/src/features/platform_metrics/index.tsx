import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'platform_metrics',
  title: 'Platform metrics',
  section: 'Observability',
  parent: 'obs_dashboard',
  path: 'observability/platform-metrics',
  icon: '▤',
  order: 30,
  element: <Page />,
};
export default mod;
