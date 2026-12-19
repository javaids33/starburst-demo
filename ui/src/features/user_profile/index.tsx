import { lazy } from 'react';
import { Link } from 'react-router-dom';
import { registerTopbarItem } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

// One module per feature: the profile pages live under Insights; "My queries" (spec: Query/mine)
// is a nested route reached through this topbar link.
registerTopbarItem({
  id: 'user_profile.mine',
  order: 60,
  Component: () => <Link to="/insights/users/mine">My queries</Link>,
});

const mod: FeatureModule = {
  id: 'user_profile',
  title: 'Users',
  section: 'Insights',
  parent: 'query_history',
  path: 'insights/users/*',
  icon: '☺',
  order: 30,
  element: <Page />,
};
export default mod;
