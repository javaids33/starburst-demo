import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'tuning_advisor',
  title: 'Tuning advisor',
  section: 'Insights',
  path: 'insights/tuning',
  icon: '\u2699',
  order: 40,
  // Nested under Query history so the top level stays within the 25-entry budget (ui_shell).
  parent: 'query_history',
  element: <Page />,
};
export default mod;
