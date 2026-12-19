import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'obs_dashboard',
  title: 'Overview',
  section: 'Observability',
  path: 'observability',
  icon: '\u25A6',
  order: 0,
  element: <Page />,
};
export default mod;
