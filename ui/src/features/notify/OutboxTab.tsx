import { useState } from 'react';
import { DataTable, EmptyState, ErrorState, FilterBar, JsonViewer, Modal, Spinner, StatusBadge, type Column } from '../../shell/components';
import { useChannels, useOutbox } from './queries';
import { OUTBOX_STATUSES, type OutboxRow } from './model';

const STATUS_FIELD = {
  key: 'status',
  label: 'Status',
  type: 'select' as const,
  options: OUTBOX_STATUSES.map((s) => ({ value: s, label: s })),
};

export default function OutboxTab() {
  const [filters, setFilters] = useState<Record<string, string>>({ status: '' });
  const [selected, setSelected] = useState<OutboxRow | null>(null);
  const outbox = useOutbox(filters.status);
  const channels = useChannels();

  const channelName = (id: number | null) => channels.data?.items.find((c) => c.id === id)?.name ?? (id == null ? '' : `#${id}`);

  const columns: Column[] = [
    { key: 'created_at', label: 'Created', type: 'time', width: 190 },
    { key: 'payload', label: 'Alert', width: 320, render: (v) => String((v as { title?: string } | null)?.title ?? '') },
    { key: 'status', label: 'Status', width: 110, render: (v) => <StatusBadge state={v == null ? null : String(v)} /> },
    { key: 'channel_id', label: 'Channel', width: 160, render: (v) => channelName(v as number | null) },
    { key: 'recipient', label: 'Recipient', width: 200 },
    { key: 'attempts', label: 'Attempts', type: 'number', width: 90 },
    { key: 'last_error', label: 'Last error', width: 280 },
    { key: 'sent_at', label: 'Sent', type: 'time', width: 190 },
  ];

  const filterBar = <FilterBar fields={[STATUS_FIELD]} value={filters} onChange={setFilters} />;
  if (outbox.isLoading) return <div>{filterBar}<Spinner label="Loading outbox" /></div>;
  if (outbox.error) return <div>{filterBar}<ErrorState error={outbox.error} onRetry={() => void outbox.refetch()} /></div>;
  const rows = outbox.data?.items ?? [];

  return (
    <div>
      {filterBar}
      {rows.length === 0 ? (
        <EmptyState title="Outbox is empty" description="Deliveries appear here once an alert is sent to a channel." />
      ) : (
        <DataTable
          columns={columns}
          rows={rows as unknown as Record<string, unknown>[]}
          onRowClick={(r) => setSelected(r as unknown as OutboxRow)}
          csvName="alerts-outbox"
        />
      )}
      <Modal open={!!selected} onClose={() => setSelected(null)} title={selected ? `Delivery #${selected.id}` : undefined}>
        {selected && (
          <div>
            <p>
              <StatusBadge state={selected.status} /> {selected.attempts} attempt(s)
            </p>
            {selected.last_error && <pre>{selected.last_error}</pre>}
            <JsonViewer value={selected.payload ?? {}} />
          </div>
        )}
      </Modal>
    </div>
  );
}
