/** Builds the EditorCtx handed to registered editor actions (registerEditorAction). */
import type { ReactNode } from 'react';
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

export function buildEditorCtx(h: CtxHandles): EditorCtx {
  return {
    sql: h.getText(),
    selection: h.getSelection(),
    catalog: h.catalog,
    schema: h.schema,
    setMarkers: (m) => h.setMarkers(m),
    openPanel: (t, n) => h.openPanel(t, n),
    insertText: (t) => h.insertText(t),
  };
}

/** Monaco MarkerSeverity numeric values. */
export const SEVERITY = { hint: 1, info: 2, warning: 4, error: 8 } as const;
