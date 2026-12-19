import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import './register';

const Page = lazy(() => import('./Page'));

// Mostly an editor extension (the Validate action registers in ./register). The page is reachable by URL only.
const mod: FeatureModule = {
  id: 'sql_lint',
  title: 'SQL validation',
  section: 'Query',
  path: 'sql/lint',
  icon: '\u2713',
  order: 9,
  hidden: true,
  element: <Page />,
};
export default mod;
