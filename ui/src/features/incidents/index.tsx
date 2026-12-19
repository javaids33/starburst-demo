import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

import './incidents.css';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'incidents',
  title: 'Incidents',
  section: 'Observability',
  path: 'observability/incidents',
  icon: '\u26A0',
  order: 10,
  element: <Page />,
};
export default mod;
