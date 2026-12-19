import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { pushToast } from '../../shell/components';
import type { Alert, ListResponse, Rule, RuleInput } from './types';

export function useRules() {
  return useQuery({
    queryKey: ['cost_alerts', 'rules'],
    queryFn: () => api.get<ListResponse<Rule>>('/cost_alerts/rules'),
  });
}

export function useAlerts() {
  return useQuery({
    queryKey: ['cost_alerts', 'alerts'],
    queryFn: () => api.get<ListResponse<Alert>>('/cost_alerts/alerts', { limit: 200 }),
    refetchInterval: 60_000,
  });
}

export function useSaveRule(editId: number | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: RuleInput) =>
      editId == null
        ? api.post<Rule>('/cost_alerts/rules', body)
        : api.put<Rule>(`/cost_alerts/rules/${editId}`, body),
    onSuccess: () => {
      pushToast('Rule saved', 'success');
      void qc.invalidateQueries({ queryKey: ['cost_alerts', 'rules'] });
    },
    onError: (e: Error) => pushToast(`Save failed: ${e.message}`, 'error'),
  });
}

export function useDeleteRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.del<{ deleted: number }>(`/cost_alerts/rules/${id}`),
    onSuccess: () => {
      pushToast('Rule deleted', 'success');
      void qc.invalidateQueries({ queryKey: ['cost_alerts', 'rules'] });
    },
    onError: (e: Error) => pushToast(`Delete failed: ${e.message}`, 'error'),
  });
}

export function useEvaluateNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ rules: number; alerts: number }>('/cost_alerts/evaluate'),
    onSuccess: (r) => {
      pushToast(`Evaluated ${r.rules} rule(s), ${r.alerts} new alert(s)`, 'success');
      void qc.invalidateQueries({ queryKey: ['cost_alerts', 'alerts'] });
    },
    onError: (e: Error) => pushToast(`Evaluation failed: ${e.message}`, 'error'),
  });
}
