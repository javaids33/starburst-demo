import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'nl2sql_eval',
  title: 'NL2SQL eval',
  section: 'Admin',
  path: 'admin/nl2sql-eval',
  icon: '\u2713',
  order: 20,
  element: <Page />,
};
export default mod;
