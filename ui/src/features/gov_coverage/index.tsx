import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'gov_coverage',
  title: 'Metadata coverage',
  section: 'Governance',
  parent: 'gov_tags',
  path: 'governance/coverage',
  icon: '\u25a4',
  order: 40,
  element: <Page />,
};
export default mod;
