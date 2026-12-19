import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'chargeback',
  title: 'Chargeback',
  section: 'Insights',
  parent: 'cost_model',
  path: 'insights/chargeback',
  icon: '%',
  order: 30,
  element: <Page />,
};
export default mod;
