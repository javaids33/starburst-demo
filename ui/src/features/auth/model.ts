import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { pushToast } from '../../shell/components';
import { errorMessage } from '../../shell/components/basic';

export type AuthUser = { user_name: string; roles: string[]; disabled: boolean; created_at: string | null };
export type Page<T> = { items: T[]; total: number };
export const ROLES = ['user', 'admin'] as const;

export const USERS_KEY = ['auth', 'users'];

export const useUsers = () =>
  useQuery({ queryKey: USERS_KEY, queryFn: () => api.get<Page<AuthUser>>('/auth/users'), retry: false });

export function useWrite<T = void>(fn: (input: T) => Promise<unknown>, okText: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: USERS_KEY });
      pushToast(okText, 'success');
    },
    onError: (e) => pushToast(errorMessage(e), 'error', 8000),
  });
}
