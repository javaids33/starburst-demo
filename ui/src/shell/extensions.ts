import { createElement, Suspense, useState, type ComponentType, type ReactNode } from 'react';
import type { TableRef } from './types';

export type TableCtx = TableRef & { connector: string };

export interface TableTab {
  id: string;
  label: string;
  order?: number;
  when?: (t: TableCtx) => boolean;
  Component: ComponentType<{ table: TableCtx }>;
}
export interface TableBadge {
  id: string;
  Component: ComponentType<{ table: TableCtx }>;
}
export interface Marker {
  startLineNumber: number;
  startColumn: number;
  endLineNumber: number;
  endColumn: number;
  message: string;
  severity: 'error' | 'warning' | 'info' | 'hint';
}
export interface EditorCtx {
  sql: string;
  selection: string;
  catalog?: string;
  schema?: string;
  setMarkers(markers: Marker[]): void;
  openPanel(title: string, node: ReactNode): void;
  insertText(text: string): void;
}
export interface EditorAction {
  id: string;
  label: string;
  run(ctx: EditorCtx): void | Promise<void>;
}
export interface TopbarItem {
  id: string;
  order?: number;
  Component: ComponentType;
}
export interface CompletionItem {
  label: string;
  insertText?: string;
  detail?: string;
  kind?: string;
  /** Ranking hint: higher sorts earlier within its kind (usage-based sources use it). */
  score?: number;
}
export interface CompletionContext {
  sql: string;
  prefix: string;
  catalog?: string;
  schema?: string;
  [k: string]: unknown;
}
export interface CompletionSource {
  id: string;
  provide(ctx: CompletionContext): Promise<CompletionItem[]>;
}
export interface FeaturePanel {
  id: string;
  Component: ComponentType<Record<string, unknown>>;
}

export const SLOTS = ['table.sidebar', 'query.detail', 'mv.detail', 'workflow.history', 'dag.run'] as const;

type SessionProvider = () => Record<string, string>;

/** Re-registering an id replaces the earlier entry (HMR / repeated imports are idempotent). */
function upsert<T extends { id: string }>(list: T[], item: T) {
  const i = list.findIndex((x) => x.id === item.id);
  if (i >= 0) list[i] = item;
  else list.push(item);
}

const tableTabs: TableTab[] = [];
const tableBadges: TableBadge[] = [];
const editorActions: EditorAction[] = [];
const topbarItems: TopbarItem[] = [];
const completionSources: CompletionSource[] = [];
const panels = new Map<string, FeaturePanel[]>();
const sessionProviders = new Map<string, SessionProvider>();
const listeners = new Set<() => void>();
let version = 0;
const bump = () => {
  version++;
  listeners.forEach((l) => l());
};

/** For useSyncExternalStore consumers (the layout re-renders when late registrations arrive). */
export const subscribeExtensions = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};
export const extensionsVersion = () => version;

export function registerTableTab(t: TableTab) {
  upsert(tableTabs, t);
  bump();
}
export function getTableTabs(t: TableCtx): TableTab[] {
  return tableTabs
    .filter((x) => !x.when || x.when(t))
    .sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
}
export function registerTableBadge(b: TableBadge) {
  upsert(tableBadges, b);
  bump();
}
export const getTableBadges = (): TableBadge[] => [...tableBadges];
export function registerEditorAction(a: EditorAction) {
  upsert(editorActions, a);
  bump();
}
export const getEditorActions = (): EditorAction[] => [...editorActions];
export function registerTopbarItem(i: TopbarItem) {
  upsert(topbarItems, i);
  bump();
}
export const getTopbarItems = (): TopbarItem[] =>
  [...topbarItems].sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
export function registerCompletionSource(s: CompletionSource) {
  upsert(completionSources, s);
  bump();
}
export const getCompletionSources = (): CompletionSource[] => [...completionSources];
export function registerFeaturePanel(slot: string, p: FeaturePanel) {
  const list = panels.get(slot) ?? [];
  upsert(list, p);
  panels.set(slot, list);
  bump();
}
export const getFeaturePanels = (slot: string): FeaturePanel[] => [...(panels.get(slot) ?? [])];
export function registerSessionProvider(id: string, fn: SessionProvider) {
  sessionProviders.set(id, fn);
  bump();
}
/** Merge of every provider's session properties (provider failures are ignored). */
export function collectSessionProperties(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const fn of sessionProviders.values()) {
    try {
      Object.assign(out, fn());
    } catch (e) {
      console.warn('[extensions] session provider failed', e);
    }
  }
  return out;
}

/** Test helper: clear every registry. */
export function resetExtensions() {
  tableTabs.length = 0;
  tableBadges.length = 0;
  editorActions.length = 0;
  topbarItems.length = 0;
  completionSources.length = 0;
  panels.clear();
  sessionProviders.clear();
  bump();
}

/** Renders registered badges and tabs for a table. catalog_explorer embeds this. */
export function TableExtensionsView({ table, connector }: { table: TableRef; connector: string }): ReactNode {
  const ctx: TableCtx = { ...table, connector };
  return createElement(TableExtensionsInner, { ctx });
}

function TableExtensionsInner({ ctx }: { ctx: TableCtx }) {
  const tabs = getTableTabs(ctx);
  const badges = getTableBadges();
  const [active, setActive] = useState<string | null>(null);
  const current = tabs.find((t) => t.id === active) ?? tabs[0];
  return createElement(
    'div',
    { className: 'sk-table-ext' },
    badges.length > 0 &&
      createElement(
        'div',
        { className: 'sk-table-badges' },
        badges.map((b) => createElement(Suspense, { key: b.id, fallback: null }, createElement(b.Component, { table: ctx }))),
      ),
    tabs.length > 0 &&
      createElement(
        'div',
        { className: 'sk-tabs', role: 'tablist' },
        tabs.map((t) =>
          createElement(
            'button',
            {
              key: t.id,
              role: 'tab',
              'aria-selected': t.id === current?.id,
              className: 'sk-tab' + (t.id === current?.id ? ' active' : ''),
              onClick: () => setActive(t.id),
            },
            t.label,
          ),
        ),
      ),
    current &&
      createElement(
        'div',
        { className: 'sk-tab-body', role: 'tabpanel' },
        // a lazy tab Component must not suspend the tab bar
        createElement(Suspense, { fallback: createElement('div', { className: 'sk-muted' }, 'Loading...') }, createElement(current.Component, { table: ctx })),
      ),
  );
}
