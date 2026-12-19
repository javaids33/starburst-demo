import { useMutation, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { errorMessage, pushToast } from '../../shell/components';
import type { DecisionResult, InventoryRow, Items } from './types';

export const GOV_INV = '/gov_inventory';
export const GOV_TAGS = '/gov_tags';
export const GOV_OWNER = '/gov_owner_inference';

/** Object-scoped gov_tags path, e.g. /gov_tags/objects/iceberg.demo.t/tags. */
export const objectPath = (fqn: string, part: string) => `${GOV_TAGS}/objects/${encodeURI(fqn)}/${part}`;

export const qk = {
  root: ['gov_metadata_ui'] as const,
  roots: (untagged: boolean) => ['gov_metadata_ui', 'roots', untagged ? 'untagged' : 'all'] as const,
  children: (id: string, untagged: boolean) => ['gov_metadata_ui', 'children', id, untagged ? 'untagged' : 'all'] as const,
  search: (q: string, untagged: boolean) => ['gov_metadata_ui', 'search', q, untagged ? 'untagged' : 'all'] as const,
  effective: (fqn: string) => ['gov_metadata_ui', 'effective', fqn] as const,
  tags: (fqn: string) => ['gov_metadata_ui', 'tags', fqn] as const,
  contacts: (fqn: string) => ['gov_metadata_ui', 'contacts', fqn] as const,
  history: (fqn: string) => ['gov_metadata_ui', 'history', fqn] as const,
  writers: (fqn: string) => ['gov_metadata_ui', 'writers', fqn] as const,
  suggestions: ['gov_metadata_ui', 'suggestions', 'pending'] as const,
  tagKeys: ['gov_metadata_ui', 'tag-keys'] as const,
};

/** Every mutation in this console refreshes the whole feature's cached reads. */
export function invalidateMetadata(qc: QueryClient) {
  return qc.invalidateQueries({ queryKey: qk.root });
}

export interface ListParams {
  level?: string;
  catalog?: string;
  q?: string;
  untagged?: boolean;
  limit?: number;
}

export function listObjects(p: ListParams): Promise<Items<InventoryRow>> {
  return api.get<Items<InventoryRow>>(`${GOV_INV}/objects`, {
    level: p.level,
    catalog: p.catalog,
    q: p.q,
    untagged: p.untagged ? true : undefined,
    limit: p.limit ?? 100,
  });
}

export function useDecideSuggestion() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (a: { id: number; verb: 'accept' | 'reject' }) =>
      api.post<DecisionResult>(`${GOV_TAGS}/suggestions/${a.id}/${a.verb}`),
    onSuccess: (res, a) => {
      invalidateMetadata(qc);
      if (a.verb === 'accept' && res.applied === false) {
        pushToast('Accepted, but not applied: a protected manual value already exists', 'warn');
      } else {
        pushToast(a.verb === 'accept' ? 'Suggestion accepted' : 'Suggestion rejected', 'success');
      }
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
}
