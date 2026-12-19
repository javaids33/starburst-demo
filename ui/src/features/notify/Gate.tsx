import type { ReactNode } from 'react';
import { useFeatures } from '../../shell/api';
import { EmptyState, ErrorState, Spinner } from '../../shell/components';

/** Shows the children only when the notify feature loaded with status ok. */
export function NotifyGate({ children }: { children: ReactNode }) {
  const features = useFeatures();
  if (features.isLoading) return <Spinner label="Loading features" />;
  if (features.error) return <ErrorState error={features.error} onRetry={() => void features.refetch()} />;
  const installed = !!features.data?.some((f) => f.id === 'notify' && f.status === 'ok');
  if (!installed) {
    return <EmptyState title="Alerts are not installed" description="The notify feature is not loaded on this server." />;
  }
  return <>{children}</>;
}
