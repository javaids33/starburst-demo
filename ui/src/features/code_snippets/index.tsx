import { lazy } from 'react';
import { registerEditorAction } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { SnippetsPanel } from './CodeSnippets';

const Page = lazy(() => import('./Page'));

registerEditorAction({
  id: 'code_snippets.get',
  label: 'Get code',
  run: (ctx) => {
    ctx.openPanel(
      'Get code',
      <SnippetsPanel key={String(Date.now())} sql={ctx.sql} catalog={ctx.catalog} schema={ctx.schema} />,
    );
  },
});

const mod: FeatureModule = {
  id: 'code_snippets',
  title: 'Code snippets',
  section: 'Query',
  path: 'query/snippets',
  icon: '</>',
  order: 90,
  hidden: true,
  parent: 'query_editor',
  element: <Page />,
};
export default mod;
