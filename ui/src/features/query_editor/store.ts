/** Editor tab model persisted to localStorage 'starkey.editor.tabs'. */

export const TABS_KEY = 'starkey.editor.tabs';

export interface EditorTab {
  id: string;
  title: string;
  sql: string;
  catalog?: string;
  schema?: string;
  savedId?: string;
}
export interface TabsState {
  tabs: EditorTab[];
  active: string;
}

let seq = 0;
export function newTabId(): string {
  seq++;
  return `t${Date.now().toString(36)}${seq}`;
}

export function newTab(init: Partial<EditorTab> = {}, n = 1): EditorTab {
  return { id: newTabId(), title: `Query ${n}`, sql: '', ...init };
}

export function loadTabs(): TabsState {
  try {
    const raw = localStorage.getItem(TABS_KEY);
    if (raw) {
      const p = JSON.parse(raw) as TabsState;
      if (Array.isArray(p.tabs) && p.tabs.length > 0 && p.tabs.every((t) => typeof t.id === 'string' && typeof t.sql === 'string')) {
        return { tabs: p.tabs, active: p.tabs.some((t) => t.id === p.active) ? p.active : p.tabs[0].id };
      }
    }
  } catch {
    /* fall through */
  }
  const t = newTab();
  return { tabs: [t], active: t.id };
}

export function saveTabs(s: TabsState): void {
  try {
    localStorage.setItem(TABS_KEY, JSON.stringify(s));
  } catch {
    /* ignore */
  }
}
