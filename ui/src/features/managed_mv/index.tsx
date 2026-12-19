import { lazy } from 'react';
import { registerEditorAction, registerTableBadge } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { TableTrustBadge } from './TableTrustBadge';

const Page = lazy(() => import('./Page'));

registerTableBadge({ id: 'managed_mv.trust', Component: TableTrustBadge });

// Editor action: the dialog module loads only when the action runs.
registerEditorAction({
  id: 'managed_mv.save_as_mv',
  label: 'Save as MV',
  async run(ctx) {
    const { SaveAsMvDialog } = await import('./SaveAsMvDialog');
    const definition = ctx.selection.trim() ? ctx.selection : ctx.sql;
    ctx.openPanel(
      'Save as materialized view',
      <SaveAsMvDialog definition={definition} defaultCatalog={ctx.catalog} defaultSchema={ctx.schema} />,
    );
  },
});

const mod: FeatureModule = {
  id: 'managed_mv',
  title: 'Materialized views',
  section: 'Workflows',
  path: 'workflows/mvs/*',
  icon: '\u25A6',
  order: 40,
  element: <Page />,
};
export default mod;
