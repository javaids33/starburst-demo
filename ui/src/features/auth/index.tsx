import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const LoginPage = lazy(() => import('./LoginPage'));
const UsersPage = lazy(() => import('./UsersPage'));

const login: FeatureModule = {
  id: 'login',
  title: 'Sign in',
  section: 'Admin',
  path: 'login',
  icon: '\u21E5',
  hidden: true,
  element: <LoginPage />,
};

const users: FeatureModule = {
  id: 'auth',
  title: 'Users',
  section: 'Admin',
  parent: 'teams',
  path: 'admin/users',
  icon: '\u263A',
  order: 20,
  element: <UsersPage />,
};

export default [login, users];
