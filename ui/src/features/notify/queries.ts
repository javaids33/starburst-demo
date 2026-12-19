import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { Channel, InboxRow, ListResponse, OutboxRow, Route } from './model';

// Query keys share the 'notify' prefix so writes can invalidate everything with one call.
export const NOTIFY_KEY = ['notify'] as const;

export const channelsKey = [...NOTIFY_KEY, 'channels'] as const;
export const routesKey = [...NOTIFY_KEY, 'routes'] as const;
export const inboxKey = [...NOTIFY_KEY, 'inbox'] as const;
export const outboxKey = [...NOTIFY_KEY, 'outbox'] as const;
export const inboxCountKey = [...NOTIFY_KEY, 'inbox-count'] as const;

export function useChannels() {
  return useQuery({
    queryKey: channelsKey,
    queryFn: () => api.get<ListResponse<Channel>>('/notify/channels'),
  });
}

export function useRoutes() {
  return useQuery({
    queryKey: routesKey,
    queryFn: () => api.get<ListResponse<Route>>('/notify/routes'),
  });
}

export function useInbox(unreadOnly: boolean) {
  return useQuery({
    queryKey: [...inboxKey, { unreadOnly }],
    queryFn: () => api.get<ListResponse<InboxRow>>('/notify/inbox', { unread: unreadOnly ? 'true' : undefined }),
  });
}

export function useOutbox(status: string) {
  return useQuery({
    queryKey: [...outboxKey, { status }],
    queryFn: () => api.get<ListResponse<OutboxRow>>('/notify/outbox', { status: status || undefined }),
  });
}
