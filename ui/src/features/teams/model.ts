import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { pushToast } from '../../shell/components';
import { errorMessage } from '../../shell/components/basic';

export type Page<T> = { items: T[]; total: number };

export type Team = {
  id: number;
  name: string;
  cost_center: string | null;
  monthly_budget_usd: number | null;
  oncall: string | null;
  member_count: number;
  mapping_count: number;
};

export type Role = 'viewer' | 'editor' | 'admin';
export const ROLES: Role[] = ['viewer', 'editor', 'admin'];

export type Member = { team: string; user_name: string; role: Role };

export const MATCH_TYPES = [
  'user',
  'user_regex',
  'group',
  'client_tag',
  'client_info_group',
  'source_prefix',
  'catalog',
] as const;
export type MatchType = (typeof MATCH_TYPES)[number];

export type Mapping = { id: number; team: string; match_type: MatchType; pattern: string; priority: number };

export type Unmapped = {
  user_name: string;
  queries: number;
  last_seen: string | null;
  sources: string[];
  groups: string[];
  suggested: { match_type: MatchType; pattern: string }[];
};

export const SINCE_OPTIONS = ['1d', '7d', '30d'] as const;

const KEY = ['teams'] as const;

export function useTeams() {
  return useQuery({ queryKey: [...KEY, 'teams'], queryFn: () => api.get<Page<Team>>('/teams') });
}

export function useMappings(team?: string) {
  return useQuery({
    queryKey: [...KEY, 'mappings', team ?? ''],
    queryFn: () => api.get<Page<Mapping>>('/teams/mappings', { team: team ?? null }),
  });
}

export function useUnmapped(since: string) {
  return useQuery({
    queryKey: [...KEY, 'unmapped', since],
    queryFn: () => api.get<Page<Unmapped>>('/teams/unmapped-users', { since }),
  });
}

export function useMembers(team: string | undefined) {
  return useQuery({
    queryKey: [...KEY, 'members', team ?? ''],
    enabled: !!team,
    queryFn: () => api.get<Page<Member>>('/teams/members', { team: team ?? null }),
  });
}

/** Runs a write, then refreshes every teams query and reports the outcome as a toast. */
export function useWrite<T>(fn: (input: T) => Promise<unknown>, okText: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: KEY });
      pushToast(okText, 'success');
    },
    onError: (e: unknown) => pushToast(errorMessage(e), 'error'),
  });
}
