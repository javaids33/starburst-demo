import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'reliability_ui',
  title: 'Reliability',
  section: 'Observability',
  path: 'reliability/*',
  icon: '\u2693',
  parent: 'freshness',
  element: <Page />,
};
export default mod;
