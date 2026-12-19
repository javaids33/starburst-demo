import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'gov_metadata_import',
  title: 'Import & export',
  section: 'Governance',
  parent: 'gov_tags',
  path: 'governance/import',
  icon: '\u21c5',
  order: 30,
  element: <Page />,
};
export default mod;
