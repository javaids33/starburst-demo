import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ErrorState, Spinner } from '../../shell/components';
import type { TableCtx } from '../../shell/extensions';
import { LineageGraph } from './LineageGraph';
import { useDecorated } from './Page';

export default function MiniMap({ table }: { table: TableCtx }) {
  const fqn = `${table.catalog}.${table.schema}.${table.table}`.toLowerCase();
  const q = useDecorated(fqn, "both", 3, false);
  const [sel, setSel] = useState<string | null>(null);
  if (q.isLoading) return <Spinner label="Loading lineage" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const g = q.data;
  if (!g || g.nodes.length === 0) return <div className="sk-muted">No lineage recorded for this table yet.</div>;
  return (
    <div>
      <LineageGraph nodes={g.nodes} edges={g.edges} root={fqn} selected={sel} onSelect={setSel} height={320} />
      <Link to={`/observability/lineage?root=${encodeURIComponent(fqn)}`}>Open full map</Link>
    </div>
  );
}
