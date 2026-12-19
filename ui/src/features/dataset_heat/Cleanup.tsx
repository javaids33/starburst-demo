import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { api } from '../../shell/api';
import { DataTable, ErrorState, Modal, Spinner, StatTile, errorMessage, fmtBytes, fmtNumber, fmtUsd, pushToast, type Column } from '../../shell/components';
import { droppable, summarizeResult, today } from './model';
import { BlockerBadges, RatingBadge } from './shared';
import type { ActionName, ActionResult, Candidate, CleanupResponse } from './types';

type Row = Candidate & Record<string, unknown>;
const SORTS = [
  ['safe', 'Safe to delete first'],
  ['bytes', 'Largest first'],
  ['idle', 'Idle longest first'],
  ['cost', 'Most expensive first'],
] as const;

export default function Cleanup({ onOpen }: { onOpen: (fqn: string) => void }) {
  const qc = useQueryClient();
  const [idle, setIdle] = useState('');
  const [sort, setSort] = useState<string>('safe');
  const [safeOnly, setSafeOnly] = useState(false);
  const [text, setText] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [dropOpen, setDropOpen] = useState(false);
  const [planned, setPlanned] = useState(today(14));
  const [note, setNote] = useState('');

  const idleNum = idle !== '' && !Number.isNaN(Number(idle)) && Number(idle) >= 1 ? Number(idle) : undefined;
  const q = useQuery({
    queryKey: ['dataset_heat', 'cleanup', idleNum, sort, safeOnly, text],
    queryFn: () => api.get<CleanupResponse>('/dataset_heat/cleanup', { idle_days: idleNum, sort, safe_only: safeOnly, q: text || undefined, limit: 2000 }),
  });
  const act = useMutation({
    mutationFn: (body: { action: ActionName; fqns: string[]; planned_for?: string; note?: string }) => api.post<ActionResult>('/dataset_heat/actions', body),
    onSuccess: (r) => {
      pushToast(summarizeResult(r), r.results.some((x) => !x.ok) ? 'warn' : 'success');
      void qc.invalidateQueries({ queryKey: ['dataset_heat'] });
      setDropOpen(false);
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const items = useMemo(() => q.data?.items ?? [], [q.data]);
  const sel = [...selected];
  const toggle = (fqn: string) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(fqn)) n.delete(fqn);
      else n.add(fqn);
      return n;
    });
  const safeIds = useMemo(() => items.filter((i) => i.safe).map((i) => i.fqn), [items]);
  const selectedBytes = items.filter((i) => selected.has(i.fqn)).reduce((s, i) => s + (i.storage_bytes ?? 0), 0);
  const dropIds = droppable(items, selected);

  const columns: Column<Row>[] = [
    {
      key: 'sel', label: '', width: 36,
      render: (_v, r) => <input type="checkbox" aria-label={`select ${r.fqn}`} checked={selected.has(r.fqn)} onChange={() => toggle(r.fqn)} onClick={(e) => e.stopPropagation()} />,
    },
    { key: 'fqn', label: 'Object', width: 290 },
    { key: 'rating', label: 'Heat', width: 90, render: (v, r) => <RatingBadge rating={r.rating} limited={r.history_limited && v != null} /> },
    { key: 'safe', label: 'Safety check', width: 330, render: (_v, r) => <BlockerBadges blockers={r.blockers} safe={r.safe} /> },
    { key: 'idle_days_effective', label: 'Idle days', type: 'number', width: 90, render: (v, r) => (r.never_read ? `${String(v)}+ (never)` : String(v)) },
    { key: 'storage_bytes', label: 'Size', type: 'bytes', width: 90 },
    { key: 'storage_usd_month', label: 'Storage $/mo', type: 'number', width: 100, render: (v) => fmtUsd(Number(v)) },
    { key: 'refresh_usd_30d', label: 'Rebuild $ 30d', type: 'number', width: 110, render: (v) => fmtUsd(Number(v)) },
    { key: 'owner', label: 'Owner', width: 120 },
    { key: 'status', label: 'Status', width: 110, render: (v) => (v ? <span className="sk-badge" data-tone={v === 'keep' ? 'success' : 'warn'}>{String(v).replace('_', ' ')}</span> : '') },
  ];

  const s = q.data?.summary;
  return (
    <div>
      <div className="sk-filterbar" role="search">
        <label>
          No reads in the last (days)
          <input className="sk-input" aria-label="Idle days" type="number" min={1} placeholder={s ? String(s.idle_days) : '60'} value={idle} onChange={(e) => setIdle(e.target.value)} style={{ width: 90 }} />
        </label>
        <label>
          Name contains
          <input className="sk-input" aria-label="Name contains" value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <label>
          Sort
          <select className="sk-input" aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value)}>
            {SORTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
        <label style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
          <input type="checkbox" checked={safeOnly} onChange={(e) => setSafeOnly(e.target.checked)} /> Safe only
        </label>
      </div>
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {s && (
        <>
          {s.history_warning && <div className="dh-warn" role="status">{s.history_warning}</div>}
          <div className="dh-tiles">
            <StatTile label="Candidates" value={fmtNumber(s.candidates)} />
            <StatTile label="Safe to delete" value={fmtNumber(s.safe)} />
            <StatTile label="Blocked" value={fmtNumber(s.blocked)} />
            <StatTile label="Reclaimable (safe)" value={fmtBytes(s.reclaim_bytes)} />
            <StatTile label="Saves per month" value={fmtUsd(s.reclaim_usd_month)} />
            <StatTile label="Rebuild spend 30d" value={fmtUsd(s.refresh_usd_30d)} />
          </div>
          <div className="dh-actions">
            <button type="button" className="sk-btn" onClick={() => setSelected(new Set(safeIds))}>Select all safe ({safeIds.length})</button>
            <button type="button" className="sk-btn" onClick={() => setSelected(new Set())} disabled={sel.length === 0}>Clear</button>
            <span className="sk-muted">{sel.length} selected, {fmtBytes(selectedBytes)}</span>
            <button type="button" className="sk-btn" disabled={sel.length === 0 || act.isPending} onClick={() => act.mutate({ action: 'deprecate', fqns: sel })}>Mark deprecated</button>
            <button type="button" className="sk-btn" disabled={sel.length === 0 || act.isPending} onClick={() => act.mutate({ action: 'notify', fqns: sel })}>Notify owner</button>
            <button type="button" className="sk-btn" disabled={sel.length === 0 || act.isPending} onClick={() => act.mutate({ action: 'keep', fqns: sel })}>Keep</button>
            <button type="button" className="sk-btn sk-btn-danger" disabled={dropIds.length === 0 || act.isPending} onClick={() => setDropOpen(true)}>Schedule drop ({dropIds.length})</button>
          </div>
          <DataTable columns={columns} rows={items as Row[]} height={560} csvName="cleanup-candidates" onRowClick={(r) => onOpen(r.fqn)} emptyText="Nothing has been idle that long" />
        </>
      )}
      <Modal
        open={dropOpen}
        onClose={() => setDropOpen(false)}
        title="Schedule drop"
        footer={
          <>
            <button type="button" className="sk-btn" onClick={() => setDropOpen(false)}>Cancel</button>
            <button type="button" className="sk-btn sk-btn-danger" disabled={act.isPending || !planned} onClick={() => act.mutate({ action: 'schedule_drop', fqns: dropIds, planned_for: planned, note: note || undefined })}>
              Schedule {dropIds.length} drop(s)
            </button>
          </>
        }
      >
        <p>
          {dropIds.length} object(s) pass the safety check. Nothing is dropped now: a planned release is created when the releases feature is installed, otherwise the objects are only tagged
          <code> lifecycle=scheduled_drop</code>. Tag an object <code>keep</code> to cancel.
        </p>
        <label className="sk-muted" style={{ display: 'block' }}>
          Planned for
          <input className="sk-input" type="date" aria-label="Planned for" min={today()} value={planned} onChange={(e) => setPlanned(e.target.value)} style={{ marginLeft: 8 }} />
        </label>
        <label className="sk-muted" style={{ display: 'block', marginTop: 8 }}>
          Note
          <input className="sk-input" aria-label="Note" value={note} onChange={(e) => setNote(e.target.value)} style={{ marginLeft: 8, width: 320 }} />
        </label>
      </Modal>
    </div>
  );
}
