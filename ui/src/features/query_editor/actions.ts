/** Builds the EditorCtx handed to registered editor actions (registerEditorAction). */
import type { ReactNode } from 'react';
import { parseTables } from './sql';
import type { EditorCtx, Marker } from '../../shell/extensions';

export interface CtxHandles {
  getText(): string;
  getSelection(): string;
  catalog?: string;
  schema?: string;
  setMarkers(markers: Marker[]): void;
  openPanel(title: string, node: ReactNode): void;
  insertText(text: string): void;
}

/** Session catalog/schema, falling back to the first fully qualified table in the SQL's FROM clause. */
export function resolveCatalogSchema(sql: string, catalog?: string, schema?: string): { catalog?: string; schema?: string } {
  if (catalog && schema) return { catalog, schema };
  const t = parseTables(sql).find((x) => x.parts.length === 3);
  return { catalog: catalog || t?.parts[0], schema: schema || t?.parts[1] };
}

export function buildEditorCtx(h: CtxHandles): EditorCtx {
  const sql = h.getText();
  const cs = resolveCatalogSchema(sql, h.catalog, h.schema);
  return {
    sql,
    selection: h.getSelection(),
    catalog: cs.catalog,
    schema: cs.schema,
    setMarkers: (m) => h.setMarkers(m),
    openPanel: (t, n) => h.openPanel(t, n),
    insertText: (t) => h.insertText(t),
  };
}

/** Monaco MarkerSeverity numeric values. */
export const SEVERITY = { hint: 1, info: 2, warning: 4, error: 8 } as const;
