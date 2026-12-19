import { lazy, Suspense } from 'react';
import { registerCompletionSource, registerTableTab, type TableCtx } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { fqnOf } from './api';
import { provide } from './complete';

const Page = lazy(() => import('./Page'));
const InsightsPanel = lazy(() => import('./InsightsPanel'));

/** "How others use this table" on every table page. */
registerTableTab({
  id: 'usage_insights',
  label: 'How others use this',
  order: 45,
  Component: ({ table }: { table: TableCtx }) => (
    <Suspense fallback={null}>
      <InsightsPanel fqn={fqnOf(table)} />
    </Suspense>
  ),
});

/** Query editor: join conditions after JOIN .. ON and common filters after WHERE, labelled "used by N people". */
registerCompletionSource({ id: 'usage_insights', provide });

const mod: FeatureModule = {
  id: 'usage_insights',
  title: 'Usage insights',
  section: 'Insights',
  path: 'insights/usage-insights',
  icon: '⦿',
  order: 25,
  parent: 'usage',
  element: <Page />,
};
export default mod;
