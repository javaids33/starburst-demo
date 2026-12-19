import { api } from '../../shell/api';
import { applyTheme } from '../../shell/layout/theme';

export type ThemePref = 'system' | 'light' | 'dark';

export interface Prefs {
  theme: ThemePref;
  default_catalog: string | null;
  default_schema: string | null;
  editor_font_size: number;
  session_defaults: Record<string, string>;
}

export interface PrefsResponse {
  user: string;
  prefs: Prefs;
}

export interface SessionProperty {
  name: string;
  value: string;
  default: string;
  type: string;
  description: string;
}

export interface SessionPropertiesResponse {
  items: SessionProperty[];
  total: number;
}

export interface FeatureRow {
  id: string;
  title: string;
  status: string;
  error: string | null;
}

export interface About {
  versions: { console_api: string; trino: string | null };
  environment: string;
  auth_mode: string;
  public_trino_url: string;
  features: FeatureRow[];
  features_ok: number;
  links: { trino_ui: string; api_docs: string };
}

export const THEME_OPTIONS: { value: ThemePref; label: string }[] = [
  { value: 'system', label: 'Follow system' },
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
];

export const FONT_MIN = 10;
export const FONT_MAX = 24;

/** Session defaults the shell merges into every runSql call. Filled from /prefs; empty until loaded. */
let sessionDefaults: Record<string, string> = {};

export function currentSessionDefaults(): Record<string, string> {
  return { ...sessionDefaults };
}

export function setCachedSessionDefaults(next: Record<string, string>): void {
  sessionDefaults = { ...next };
}

/** GET /prefs and refresh the session-default cache. */
export async function fetchPrefs(): Promise<Prefs> {
  const res = await api.get<PrefsResponse>('/settings/prefs');
  setCachedSessionDefaults(res.prefs.session_defaults ?? {});
  return res.prefs;
}

/** Load prefs at app start so the first query already carries the saved session defaults. Failures are ignored. */
export function loadPrefsQuietly(): void {
  fetchPrefs().catch(() => undefined);
}

/** PUT /prefs with a partial update. Null clears a key. */
export async function savePrefs(patch: Partial<Prefs>): Promise<Prefs> {
  const res = await api.put<PrefsResponse>('/settings/prefs', patch);
  setCachedSessionDefaults(res.prefs.session_defaults ?? {});
  return res.prefs;
}

/** Store the theme choice the same way the shell's theme toggle does, so it takes effect immediately. */
export function applyThemePref(theme: ThemePref): void {
  try {
    if (theme === 'system') localStorage.removeItem('console.theme');
    else localStorage.setItem('console.theme', theme);
  } catch {
    /* private mode: the page still applies the theme */
  }
  applyTheme(theme === 'system' ? null : theme);
}

/** Overrides as edited: an entry means "send this value with every query". */
export function withOverride(overrides: Record<string, string>, name: string, value: string): Record<string, string> {
  return { ...overrides, [name]: value };
}

export function withoutOverride(overrides: Record<string, string>, name: string): Record<string, string> {
  const next = { ...overrides };
  delete next[name];
  return next;
}

export function sameOverrides(a: Record<string, string>, b: Record<string, string>): boolean {
  const ka = Object.keys(a).sort();
  const kb = Object.keys(b).sort();
  return ka.length === kb.length && ka.every((k, i) => k === kb[i] && a[k] === b[k]);
}
