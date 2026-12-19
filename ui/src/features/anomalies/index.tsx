import { lazy } from 'react';
import { registerFeaturePanel } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { AnomalyPanel } from './panel';

const Page = lazy(() => import('./Page'));

registerFeaturePanel('query.detail', { id: 'anomalies.panel', Component: AnomalyPanel });

const mod: FeatureModule = {
  id: 'anomalies',
  title: 'Runtime anomalies',
  section: 'Insights',
  path: 'insights/anomalies',
  icon: '\u26A0',
  order: 30,
  element: <Page />,
};
export default mod;
