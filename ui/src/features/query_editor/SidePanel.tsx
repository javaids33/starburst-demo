import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, ErrorState, Spinner, useToast } from '../../shell/components';
import type { EditorTab } from './store';

interface HistoryRow {
  query_id: string;
  state: string;
  sql: string;
  end_time?: string | null;
  wall_s?: number | null;
  output_rows?: number | null;
  error_code?: string | null;
}
export interface SavedRow {
  id: string;
  owner: string;
  title: string;
  sql: string;
  catalog?: string | null;
  schema_name?: string | null;
  description?: string | null;
  tags?: string[];
  shared: boolean;
  starred: boolean;
  updated_at?: string;
}

const items = <T,>(d: unknown): T[] => (Array.isArray(d) ? (d as T[]) : ((d as { items?: T[] } | null)?.items ?? []));

export function HistoryList({ onOpen }: { onOpen(sql: string): void }) {
  const [q, setQ] = useState('');
  const h = useQuery({
    queryKey: ['qe', 'history', q],
    queryFn: () => api.get<unknown>('/query_editor/history', { mine: true, q: q || undefined, limit: 50 }),
    refetchInterval: 5000,
    retry: false,
  });
  const rows = items<HistoryRow>(h.data);
  return (
    <div className="qe-side-body" data-testid="history">
      <input className="qe-search" placeholder="Search history" value={q} onChange={(e) => setQ(e.target.value)} />
      {h.isLoading && <Spinner />}
      {h.error && <ErrorState error={h.error} />}
      {!h.isLoading && !h.error && rows.length === 0 && <EmptyState title="No history yet" />}
      {rows.map((r) => (
        <div key={r.query_id} className="qe-item" onClick={() => onOpen(r.sql)} title={r.sql}>
          <div className="qe-item-sql">{r.sql.replace(/\s+/g, ' ').slice(0, 120)}</div>
          <div className="qe-item-meta">
            <span className={r.state === 'FINISHED' ? 'qe-ok' : 'qe-err-text'}>{r.state}</span>
            {r.wall_s != null && <span>{r.wall_s.toFixed(1)}s</span>}
            {r.output_rows != null && <span>{r.output_rows} rows</span>}
            {r.end_time && <span>{new Date(r.end_time).toLocaleTimeString()}</span>}
          </div>
        </div>
      ))}
    </div>
  );
}

export function SavedList({ tab, onOpen, onSavedId }: { tab: EditorTab; onOpen(r: SavedRow): void; onSavedId(id: string, title: string): void }) {
  const [q, setQ] = useState('');
  const [title, setTitle] = useState('');
  const qc = useQueryClient();
  const toast = useToast();
  const list = useQuery({
    queryKey: ['qe', 'saved', q],
    queryFn: () => api.get<unknown>('/query_editor/saved', { q: q || undefined }),
    retry: false,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ['qe', 'saved'] });
  const fail = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Request failed');
  const save = useMutation({
    mutationFn: async () => {
      const body = { title: title || tab.title, sql: tab.sql, catalog: tab.catalog || undefined, schema_name: tab.schema || undefined };
      if (tab.savedId) {
        try {
          return await api.put<SavedRow>(`/query_editor/saved/${tab.savedId}`, body);
        } catch {
          /* not the owner or deleted: save as new */
        }
      }
      return api.post<SavedRow>('/query_editor/saved', body);
    },
    onSuccess: (r) => {
      onSavedId(r.id, r.title);
      setTitle('');
      toast.success('Saved');
      refresh();
    },
    onError: fail,
  });
  const star = useMutation({ mutationFn: (id: string) => api.post(`/query_editor/saved/${id}/star`), onSuccess: refresh, onError: fail });
  const share = useMutation({
    mutationFn: (r: SavedRow) =>
      api.put(`/query_editor/saved/${r.id}`, { title: r.title, sql: r.sql, catalog: r.catalog, schema_name: r.schema_name, description: r.description, tags: r.tags, shared: !r.shared }),
    onSuccess: refresh,
    onError: fail,
  });
  const del = useMutation({ mutationFn: (id: string) => api.del(`/query_editor/saved/${id}`), onSuccess: refresh, onError: fail });
  const dup = useMutation({ mutationFn: (id: string) => api.post(`/query_editor/saved/${id}/duplicate`), onSuccess: refresh, onError: fail });

  const rows = items<SavedRow>(list.data);
  return (
    <div className="qe-side-body" data-testid="saved">
      <div className="qe-saverow">
        <input className="qe-search" placeholder={`Title (${tab.title})`} value={title} onChange={(e) => setTitle(e.target.value)} />
        <button type="button" className="sk-btn" disabled={!tab.sql.trim() || save.isPending} onClick={() => save.mutate()}>
          {tab.savedId ? 'Update' : 'Save'}
        </button>
      </div>
      <input className="qe-search" placeholder="Search saved queries" value={q} onChange={(e) => setQ(e.target.value)} />
      {list.isLoading && <Spinner />}
      {list.error && <ErrorState error={list.error} />}
      {!list.isLoading && !list.error && rows.length === 0 && <EmptyState title="No saved queries" />}
      {rows.map((r) => (
        <div key={r.id} className="qe-item">
          <div className="qe-item-title" onClick={() => onOpen(r)}>
            {r.title}
          </div>
          <div className="qe-item-sql" onClick={() => onOpen(r)}>{r.sql.replace(/\s+/g, ' ').slice(0, 100)}</div>
          <div className="qe-item-meta">
            <button type="button" className="sk-btn sk-btn-ghost" title="Star" onClick={() => star.mutate(r.id)}>{r.starred ? '\u2605' : '\u2606'}</button>
            <button type="button" className="sk-btn sk-btn-ghost" title="Toggle sharing" onClick={() => share.mutate(r)}>{r.shared ? 'shared' : 'private'}</button>
            <button type="button" className="sk-btn sk-btn-ghost" onClick={() => dup.mutate(r.id)}>duplicate</button>
            <button type="button" className="sk-btn sk-btn-ghost" onClick={() => del.mutate(r.id)}>delete</button>
            <span>{r.owner}</span>
          </div>
        </div>
      ))}
    </div>
  );
}
