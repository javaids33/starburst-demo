import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { api, useFeatureInstalled } from '../../shell/api';
import { inboxCountKey } from './queries';
import { unreadCountFrom } from './model';

/** Topbar bell with the unread inbox count. Renders nothing when the notify feature is not installed. */
export function NotifyBell() {
  const installed = useFeatureInstalled('notify');
  const navigate = useNavigate();
  const count = useQuery({
    queryKey: inboxCountKey,
    queryFn: () => api.get<unknown>('/notify/inbox/count'),
    enabled: installed,
    refetchInterval: 30_000,
    retry: false,
  });
  if (!installed) return null;
  const unread = unreadCountFrom(count.data);
  return (
    <button
      type="button"
      className="sk-btn sk-btn-ghost"
      aria-label={`Alerts, ${unread} unread`}
      title="Alerts inbox"
      onClick={() => navigate('/observability/alerts')}
    >
      Alerts{' '}
      {unread > 0 && (
        <span className="sk-badge" data-tone="danger" data-testid="notify-unread">
          {unread}
        </span>
      )}
    </button>
  );
}
