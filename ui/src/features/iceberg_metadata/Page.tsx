import { useSearchParams } from 'react-router-dom';
import { EmptyState, FqnPicker, PageHeader } from '../../shell/components';
import type { TableRef } from '../../shell/types';
import IcebergPanel from './IcebergPanel';

/** Standalone page: pick a table (catalog.schema.table) and browse its Iceberg metadata. */
export default function IcebergMetadataPage() {
  const [params, setParams] = useSearchParams();
  const fqn = params.get('table') ?? '';
  const parts = fqn.split('.');
  const table: TableRef | null =
    parts.length === 3 && parts.every((p) => p.length > 0) ? { catalog: parts[0], schema: parts[1], table: parts[2] } : null;

  return (
    <div>
      <PageHeader
        title="Iceberg metadata"
        subtitle="Snapshots, files, partitions, history, manifests, refs and properties of an Iceberg table."
      />
      <FqnPicker
        level="table"
        value={fqn}
        onChange={(v) => setParams(v ? { table: v } : {}, { replace: true })}
      />
      {table ? (
        <IcebergPanel table={table} />
      ) : (
        <EmptyState title="Pick an Iceberg table" description="Choose a catalog, schema and table above." />
      )}
    </div>
  );
}
