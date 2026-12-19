import { lazy } from 'react';
import { registerFeaturePanel, registerTableBadge } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { SubscribeBadge, SubscribePanel } from './SubscribePanel';

registerTableBadge({ id: 'subscriptions.badge', Component: SubscribeBadge });
registerFeaturePanel('table.sidebar', { id: 'subscriptions.panel', Component: SubscribePanel });

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'subscriptions',
  title: 'My subscriptions',
  section: 'Observability',
  parent: 'incidents',
  path: 'observability/subscriptions',
  icon: '\u2606',
  order: 40,
  element: <Page />,
};
export default mod;
