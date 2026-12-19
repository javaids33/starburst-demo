import { lazy } from 'react';
import { registerTableTab } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));
const MiniMap = lazy(() => import('./MiniMap'));

registerTableTab({ id: 'lineage_ui', label: 'Lineage', order: 30, Component: MiniMap });

const mod: FeatureModule = {
  id: 'lineage_ui',
  title: 'Lineage',
  section: 'Observability',
  path: 'observability/lineage',
  icon: '\u2442',
  element: <Page />,
};
export default mod;
