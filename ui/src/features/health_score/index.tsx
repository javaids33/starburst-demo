import { lazy } from 'react';
import { registerTableBadge } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { HealthBadge } from './Badge';

registerTableBadge({ id: 'health_score', Component: HealthBadge });

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'health_score',
  title: 'Health score',
  section: 'Observability',
  path: 'observability/health-score',
  icon: '\u2665',
  parent: 'freshness',
  element: <Page />,
};
export default mod;
