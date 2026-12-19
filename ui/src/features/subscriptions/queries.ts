import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { SUBS_KEY, type ListResponse, type Sub } from './model';

export function useMySubs() {
  return useQuery({
    queryKey: [...SUBS_KEY, 'mine'],
    queryFn: () => api.get<ListResponse<Sub>>('/subscriptions/mine'),
  });
}

export function useSubscribe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Sub> & { subject_fqn: string }) => api.post<Sub>('/subscriptions/subs', body),
    onSuccess: () => qc.invalidateQueries({ queryKey: SUBS_KEY }),
  });
}

export function useUpdateSub() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: Partial<Sub> & { id: number }) => api.put<Sub>(`/subscriptions/subs/${id}`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: SUBS_KEY }),
  });
}

export function useUnsubscribe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.del(`/subscriptions/subs/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: SUBS_KEY }),
  });
}
