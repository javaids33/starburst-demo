import { lazy } from 'react';
import { registerFeaturePanel } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { CostCardPanel } from './panel';

const Page = lazy(() => import('./Page'));

registerFeaturePanel('query.detail', { id: 'cost_model.card', Component: CostCardPanel });

const mod: FeatureModule = {
  id: 'cost_model',
  title: 'Cost',
  section: 'Insights',
  path: 'insights/cost',
  icon: '$',
  order: 20,
  element: <Page />,
};
export default mod;
