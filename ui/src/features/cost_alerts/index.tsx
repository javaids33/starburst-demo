import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'cost_alerts',
  title: 'Cost alerts',
  section: 'Insights',
  path: 'insights/cost-alerts',
  icon: '!',
  order: 30,
  parent: 'cost_model',
  element: <Page />,
};
export default mod;
