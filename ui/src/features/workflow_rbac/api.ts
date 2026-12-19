import { api } from '../../shell/api';

export type Grant = {
  team: string;
  catalog: string;
  schema_name: string;
  allow_write: boolean;
  created_by?: string | null;
  created_at?: string | null;
};
export type Page<T> = { items: T[]; total: number };
export type BootstrapResult = { team: string; catalog: string; schema: string; sql: string; grant: Grant };

const BASE = '/workflow_rbac';

export const listGrants = () => api.get<Page<Grant>>(`${BASE}/grants`);
export const saveGrant = (g: Pick<Grant, 'team' | 'catalog' | 'schema_name' | 'allow_write'>) =>
  api.post<Grant>(`${BASE}/grants`, g);
export const deleteGrant = (g: Pick<Grant, 'team' | 'catalog' | 'schema_name'>) =>
  api.del<{ deleted: boolean }>(
    `${BASE}/grants/${encodeURIComponent(g.team)}/${encodeURIComponent(g.catalog)}/${encodeURIComponent(g.schema_name)}`,
  );
export const bootstrapTeam = (team: string, catalog?: string) =>
  api.post<BootstrapResult>(`${BASE}/teams/${encodeURIComponent(team)}/bootstrap`, catalog ? { catalog } : {});

const IDENT = /^[A-Za-z_][A-Za-z0-9_$]*$/;
/** Mirrors the API: identifiers, or '*' for a schema. Returns an error message or null. */
export function grantError(team: string, catalog: string, schema: string): string | null {
  if (!team.trim()) return 'Team is required.';
  if (!IDENT.test(catalog.trim())) return 'Catalog must be a plain identifier.';
  if (schema.trim() !== '*' && !IDENT.test(schema.trim())) return "Schema must be a plain identifier or '*'.";
  return null;
}
