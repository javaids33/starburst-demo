import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { TableRef } from '../../shell/types';

export const CONTACT_FIELDS = ['owner', 'team', 'oncall', 'support_channel'] as const;
export type ContactField = (typeof CONTACT_FIELDS)[number];

export interface EffectiveValue {
  value: string;
  inherited_from: string;
}
export interface EffectiveTag extends EffectiveValue {
  source: string;
}
export interface Effective {
  fqn: string;
  contacts: Partial<Record<ContactField, EffectiveValue>>;
  tags: Record<string, EffectiveTag>;
}
export interface TagRow {
  id: number;
  fqn: string;
  key: string;
  value: string;
  source: string;
  confidence: number | null;
}
export interface HistoryRow {
  id: number;
  fqn: string;
  key: string;
  old_value: string | null;
  new_value: string | null;
  actor: string | null;
  source: string | null;
  ts: string;
}
export interface Suggestion {
  id: number;
  fqn: string;
  field: string;
  value: string;
  source: string;
  confidence: number | null;
  rationale: string | null;
  status: string;
  created_at: string;
}
export interface Items<T> {
  items: T[];
  total: number;
}

export const BASE = '/gov_tags';

export const tableFqn = (t: TableRef): string => `${t.catalog}.${t.schema}.${t.table}`.toLowerCase();

const enc = (fqn: string) => encodeURI(fqn);
export const objectPath = (fqn: string, part: string) => `${BASE}/objects/${enc(fqn)}/${part}`;

export const keys = {
  effective: (fqn: string) => ['gov_tags', 'effective', fqn] as const,
  tags: (fqn: string) => ['gov_tags', 'tags', fqn] as const,
  contacts: (fqn: string) => ['gov_tags', 'contacts', fqn] as const,
  history: (fqn: string) => ['gov_tags', 'history', fqn] as const,
};

export function useEffective(fqn: string) {
  return useQuery({
    queryKey: keys.effective(fqn),
    queryFn: () => api.get<Effective>(objectPath(fqn, 'effective')),
    enabled: !!fqn,
    staleTime: 30_000,
    retry: false,
  });
}
