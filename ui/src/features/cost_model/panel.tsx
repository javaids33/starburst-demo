import { Suspense, lazy } from 'react';

const CostCard = lazy(() => import('./CostCard'));

/** query.detail panel; props from the host may carry the id as queryId / query_id / id. */
export function CostCardPanel(props: Record<string, unknown>) {
  const raw = props.queryId ?? props.query_id ?? props.id;
  if (typeof raw !== 'string' || !raw) return null;
  return (
    <Suspense fallback={null}>
      <CostCard queryId={raw} />
    </Suspense>
  );
}
