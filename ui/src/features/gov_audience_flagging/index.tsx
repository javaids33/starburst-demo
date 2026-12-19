import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'gov_audience_flagging',
  title: 'Audience exposure',
  section: 'Governance',
  parent: 'gov_sensitive_reads',
  path: 'governance/exposure',
  icon: '\u26A0',
  order: 40,
  element: <Page />,
};
export default mod;
