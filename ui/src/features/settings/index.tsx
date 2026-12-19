import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';
import { registerSessionProvider } from '../../shell/extensions';
import { currentSessionDefaults, loadPrefsQuietly } from './model';

const Page = lazy(() => import('./Page'));

// Saved session defaults ride along on every runSql call (merged by the shell, explicit options win).
registerSessionProvider('settings', currentSessionDefaults);
loadPrefsQuietly();

const mod: FeatureModule = {
  id: 'settings',
  title: 'Settings',
  section: 'Admin',
  path: 'admin/settings',
  icon: '\u2699',
  order: 90,
  element: <Page />,
};
export default mod;
