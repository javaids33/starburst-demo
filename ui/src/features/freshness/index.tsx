import { lazy } from 'react';
import { registerTableBadge } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { FreshnessBadge } from './Badge';

registerTableBadge({ id: 'freshness', Component: FreshnessBadge });

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'freshness',
  title: 'Freshness',
  section: 'Observability',
  path: 'observability/freshness',
  icon: '\u29D6',
  element: <Page />,
};
export default mod;
