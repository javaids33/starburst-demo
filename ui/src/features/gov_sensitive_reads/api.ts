import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export interface SummaryItem {
  key: string;
  reads: number;
  queries: number;
  users: number;
  rows_read: number;
  last_read: string | null;
}
export interface Summary {
  group_by: string;
  items: SummaryItem[];
  total: number;
  totals: { reads: number; queries: number; users: number; rows_read: number };
  stacks?: { key: string; stack: string; reads: number }[];
}
export interface ReadRow {
  id: number;
  query_id: string;
  ts: string;
  user_name: string | null;
  source: string | null;
  tool: string | null;
  fqn: string;
  column_name: string;
  sensitivity: string;
  rows_read: number | null;
  rows_approx: boolean;
  state: string | null;
}
export interface Filters {
  days: number;
  user: string;
  tool: string;
  column: string;
}
export interface Flag {
  id: number;
  fqn: string;
  column_name: string | null;
  status: string;
  reason?: string;
}

const params = (f: Filters) => ({
  from: `${f.days}d`,
  user: f.user || undefined,
  tool: f.tool || undefined,
  fqn: f.column ? f.column.split('.').slice(0, 3).join('.') : undefined,
  column_name: f.column && f.column.split('.').length > 3 ? f.column.split('.')[3] : undefined,
});

export const useSummary = (group_by: string, f: Filters, stack_by?: string) =>
  useQuery({
    queryKey: ['gov_sensitive_reads', 'summary', group_by, stack_by, f],
    queryFn: () => api.get<Summary>('/gov_sensitive_reads/summary', { ...params(f), group_by, stack_by }),
  });

export const useReads = (f: Filters) =>
  useQuery({
    queryKey: ['gov_sensitive_reads', 'reads', f],
    queryFn: () => api.get<{ items: ReadRow[]; total: number }>('/gov_sensitive_reads/reads', { ...params(f), limit: 500 }),
  });

export const useAuthMode = () =>
  useQuery({
    queryKey: ['gov_sensitive_reads', 'auth_mode'],
    queryFn: () => api.get<{ auth_mode?: string }>('/settings/public'),
    retry: false,
    staleTime: 60_000,
  });

export const useOpenFlags = (enabled: boolean) =>
  useQuery({
    queryKey: ['gov_sensitive_reads', 'flags'],
    enabled,
    retry: false,
    queryFn: () => api.get<{ items: Flag[] }>('/gov_audience_flagging/flags', { status: 'open' }),
  });
