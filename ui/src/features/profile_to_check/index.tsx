import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

// Hidden route reached from My queries ("Schedule check" link, shown only when this feature is installed).
const mod: FeatureModule = {
  id: 'profile_to_check',
  title: 'Schedule check from query',
  section: 'Query',
  path: 'checks/from-query',
  icon: '\u2713',
  hidden: true,
  element: <Page />,
};
export default mod;
