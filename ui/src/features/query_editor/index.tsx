import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'query_editor',
  title: 'Query editor',
  section: 'Query',
  path: 'query',
  icon: '\u25B6',
  order: 1,
  element: <Page />,
};
export default mod;
