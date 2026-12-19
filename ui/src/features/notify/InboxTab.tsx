import { useState, type MouseEvent } from 'react';
import { useQueryClient, useMutation } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  Modal,
  RelativeTime,
  Spinner,
  StatusBadge,
  errorMessage,
  pushToast,
  type Column,
} from '../../shell/components';
import { NOTIFY_KEY, inboxCountKey, inboxKey, useInbox } from './queries';
import { Link } from 'react-router-dom';
import { resolveAlertLink, type InboxRow } from './model';

export default function InboxTab() {
  const [unreadOnly, setUnreadOnly] = useState(true);
  const [selected, setSelected] = useState<InboxRow | null>(null);
  const inbox = useInbox(unreadOnly);
  const qc = useQueryClient();

  const markRead = useMutation({
    mutationFn: (id: number) => api.post<unknown>(`/notify/inbox/${id}/read`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: inboxKey });
      void qc.invalidateQueries({ queryKey: inboxCountKey });
      void qc.invalidateQueries({ queryKey: NOTIFY_KEY });
    },
    onError: (e) => pushToast(`Mark read failed: ${errorMessage(e)}`, 'error'),
  });

  const open = (row: InboxRow) => setSelected(row);
  const readButton = (row: InboxRow) =>
    row.read_at ? (
      <span className="sk-muted">read</span>
    ) : (
      <button
        type="button"
        className="sk-btn"
        disabled={markRead.isPending}
        onClick={(e: MouseEvent) => {
          e.stopPropagation();
          markRead.mutate(row.id);
        }}
      >
        Mark read
      </button>
    );

  const columns: Column[] = [
    { key: 'created_at', label: 'Created', type: 'time', width: 190 },
    { key: 'severity', label: 'Severity', width: 100, render: (v) => <StatusBadge state={v == null ? null : String(v)} /> },
    { key: 'title', label: 'Title', width: 480 },
    { key: 'team', label: 'Team', width: 140 },
    { key: 'read_at', label: 'Status', width: 120, render: (_v, row) => readButton(row as unknown as InboxRow) },
  ];

  if (inbox.isLoading) return <Spinner label="Loading inbox" />;
  if (inbox.error) return <ErrorState error={inbox.error} onRetry={() => void inbox.refetch()} />;
  const rows = inbox.data?.items ?? [];

  return (
    <div>
      <div className="sk-toolbar">
        <label>
          <input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} /> Unread only
        </label>
        <span className="sk-muted">{inbox.data?.total ?? rows.length} total</span>
      </div>
      {rows.length === 0 ? (
        <EmptyState title={unreadOnly ? 'No unread alerts' : 'No alerts'} description='Alerts routed to you or your team show up here. If you are not on any team, join one to receive team alerts.'
          />
      ) : (
        <DataTable
          columns={columns}
          rows={rows as unknown as Record<string, unknown>[]}
          onRowClick={(r) => open(r as unknown as InboxRow)}
          csvName="alerts-inbox"
        />
      )}
      <Modal open={!!selected} onClose={() => setSelected(null)} title={selected?.title}>
        {selected && (
          <div className="sk-stack">
            <div>
              <StatusBadge state={selected.severity} /> <RelativeTime value={selected.created_at} />
            </div>
            <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
              {selected.body || <span className="sk-muted">No details.</span>}
            </p>
            {resolveAlertLink(selected.link) && (
              <p>
                <Link to={resolveAlertLink(selected.link) as string} onClick={() => setSelected(null)}>
                  Open incident
                </Link>
              </p>
            )}
            <div>{readButton(selected)}</div>
          </div>
        )}
      </Modal>
    </div>
  );
}
