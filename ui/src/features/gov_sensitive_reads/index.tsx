import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'gov_sensitive_reads',
  title: 'Sensitive reads',
  section: 'Governance',
  path: 'governance/sensitive-reads',
  icon: '\u25C9',
  order: 30,
  element: <Page />,
};
export default mod;
