/** Registers the editor's Validate action. Imported synchronously by index.tsx so the action exists at startup. */
import { createElement } from 'react';
import { registerEditorAction, type EditorCtx } from '../../shell/extensions';
import ReadsWrites from './ReadsWrites';
import { checkSql, splitStatements, toMarkers } from './lib';

export const VALIDATE_ACTION_ID = 'sql_lint.validate';

export async function validateInEditor(ctx: EditorCtx): Promise<void> {
  const useSelection = !!ctx.selection && ctx.sql.includes(ctx.selection);
  const text = useSelection ? ctx.selection : ctx.sql;
  const base = useSelection ? ctx.sql.indexOf(ctx.selection) : 0;
  const stmts = splitStatements(text);
  const res = await checkSql(
    stmts.map((s) => s.text),
    ctx.catalog,
    ctx.schema,
  );
  ctx.setMarkers(toMarkers(res.diagnostics, stmts, ctx.sql, base));
  ctx.openPanel('Reads/Writes', createElement(ReadsWrites, { io: res.io, diagnostics: res.diagnostics }));
}

registerEditorAction({
  id: VALIDATE_ACTION_ID,
  label: 'Validate',
  run: validateInEditor,
});
