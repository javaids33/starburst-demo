import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'welcome',
  title: 'Welcome',
  section: 'Query',
  path: 'welcome',
  icon: '\u2726',
  order: 999,
  element: <Page />,
};
export default mod;
