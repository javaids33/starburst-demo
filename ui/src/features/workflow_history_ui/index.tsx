import { lazy, Suspense, type ComponentType } from 'react';
import type { FeatureModule } from '../../shell/types';
import { registerFeaturePanel } from '../../shell/extensions';
import { Spinner } from '../../shell/components';

const HistoryPage = lazy(() => import('./Page'));
const HistoryPanelLazy = lazy(() => import('./HistoryPanel').then((m) => ({ default: m.HistoryPanel })));

/** The DAG editor's History tab (workflow_ui renders every 'workflow.history' panel). */
function DagHistoryTab(props: Record<string, unknown>) {
  return (
    <Suspense fallback={<Spinner label="Loading history" />}>
      <HistoryPanelLazy {...(props as { dagId?: string; dag?: unknown })} />
    </Suspense>
  );
}

registerFeaturePanel('workflow.history', { id: 'workflow_history_ui', Component: DagHistoryTab as ComponentType<Record<string, unknown>> });

const mod: FeatureModule = {
  id: 'workflow_history_ui',
  title: 'History',
  section: 'Workflows',
  path: 'workflows/history',
  icon: '⟲',
  order: 30,
  // Nested under the DAGs entry so the top-level nav count stays within the 25 limit.
  parent: 'workflow_ui',
  element: <HistoryPage />,
};
export default mod;
