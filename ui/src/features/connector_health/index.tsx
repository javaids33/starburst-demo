import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import './connector_health.css';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'connector_health',
  title: 'Connectors',
  section: 'Observability',
  parent: 'obs_dashboard',
  path: 'observability/connectors',
  icon: '\u25CE',
  order: 30,
  element: <Page />,
};
export default mod;
