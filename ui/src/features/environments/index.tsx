import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import { registerTopbarItem } from '../../shell/extensions';
import { EnvSwitcher } from './EnvSwitcher';
import './environments.css';

const Page = lazy(() => import('./Page'));

registerTopbarItem({ id: 'environments.switcher', order: 20, Component: EnvSwitcher });

const mod: FeatureModule = {
  id: 'environments',
  title: 'Environments',
  section: 'Admin',
  parent: 'cluster_overview',
  path: 'admin/environments',
  icon: '\u2301',
  order: 20,
  element: <Page />,
};
export default mod;
