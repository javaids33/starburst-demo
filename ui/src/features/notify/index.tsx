import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import { registerTopbarItem } from '../../shell/extensions';
import { NotifyBell } from './NotifyBell';
import './notify.css';

const AlertsPage = lazy(() => import('./AlertsPage'));
const RoutingPage = lazy(() => import('./RoutingPage'));

registerTopbarItem({ id: 'notify-bell', order: 40, Component: NotifyBell });

const alerts: FeatureModule = {
  id: 'notify',
  title: 'Alerts',
  section: 'Observability',
  parent: 'incidents',
  path: 'observability/alerts',
  icon: '\u2709',
  order: 30,
  element: <AlertsPage />,
};

const routing: FeatureModule = {
  id: 'notify-routing',
  title: 'Alert routing',
  section: 'Admin',
  parent: 'teams',
  path: 'admin/alert-routing',
  icon: '\u21C4',
  order: 30,
  element: <RoutingPage />,
};

// Two pages under unrelated paths, so this index default-exports an array (see shell/registry.ts).
export default [alerts, routing];
