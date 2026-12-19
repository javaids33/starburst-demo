import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'nl2sql_ui',
  title: 'Ask in English',
  section: 'Query',
  path: 'query/ask',
  icon: '✱',
  order: 2,
  parent: 'query_editor',
  element: <Page />,
};
export default mod;
