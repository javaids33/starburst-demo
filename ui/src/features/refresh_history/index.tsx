import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'refresh_history',
  title: 'Refresh history',
  section: 'Observability',
  path: 'observability/refreshes',
  icon: '\u21BB',
  order: 20,
  element: <Page />,
};
export default mod;
