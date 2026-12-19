/** Editor completion source: join conditions after `JOIN t ON`, common filters after `WHERE` (see usage_insights API). */
import { api } from '../../shell/api';
import type { CompletionContext, CompletionItem } from '../../shell/extensions';
import type { EditorItem } from './api';

/** Cheap client-side gate so ordinary typing does not call the API. */
export function mayHaveInsights(before: string): boolean {
  const stmt = before.split(';').pop() ?? '';
  return /\bjoin\b[\s\S]*\bon\b/i.test(stmt) || /\bwhere\b/i.test(stmt);
}

let last: { key: string; items: CompletionItem[] } | null = null;

export async function provide(ctx: CompletionContext): Promise<CompletionItem[]> {
  const cursor = typeof ctx.cursor === 'number' ? ctx.cursor : ctx.sql.length;
  const before = ctx.sql.slice(0, cursor);
  if (!mayHaveInsights(before)) return [];
  const key = `${ctx.catalog ?? ''}|${ctx.schema ?? ''}|${before.replace(/[\w."$]*$/, '')}`;
  if (last && last.key === key) return last.items;
  const raw = await api.post<EditorItem[]>('/usage_insights/suggest', { sql: ctx.sql, cursor, catalog: ctx.catalog, schema: ctx.schema });
  const items = raw.map((i) => ({ label: i.label, insertText: i.insert_text, detail: i.detail, kind: i.kind, score: i.score }));
  last = { key, items };
  return items;
}

export const resetCompleteCache = () => {
  last = null;
};
