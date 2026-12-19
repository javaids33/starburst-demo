import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, ErrorState, PageHeader, Spinner, errorMessage, pushToast } from '../../shell/components';
import './gov_tags.css';
import { BASE, type Items, type Suggestion, type TagRow } from './hooks';

interface AiStatus {
  llm_available: boolean;
  llm?: { configured?: boolean; provider?: string; message?: string } | null;
}

const FIELD_OPTIONS = ['contact.owner', 'contact.team', 'contact.oncall', 'contact.support_channel', 'sensitivity'];

function AiFill() {
  const qc = useQueryClient();
  const [fqn, setFqn] = useState('');
  const st = useQuery({
    queryKey: ['gov_tags', 'ai_status'],
    queryFn: () => api.get<AiStatus>('/gov_ai_fill/status'),
    retry: false,
  });
  const gen = useMutation({
    mutationFn: () => api.post<{ suggestions?: unknown[] }>('/gov_ai_fill/generate', undefined, { fqn: fqn.trim() }),
    onSuccess: () => {
      pushToast('AI suggestions generated', 'success');
      qc.invalidateQueries({ queryKey: ['gov_tags'] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const available = st.data?.llm_available === true;
  return (
    <div className="gt-form" data-testid="gt-ai-fill">
      {st.isLoading ? null : st.error ? (
        <span className="gt-note">AI fill is not installed.</span>
      ) : available ? (
        <span className="gt-note">AI fill ready ({st.data?.llm?.provider ?? 'llm'}).</span>
      ) : (
        <span className="gt-note" data-testid="gt-ai-unconfigured">
          No LLM is configured, so AI fill falls back to name heuristics only. Configure a provider under Admin to enable it.
        </span>
      )}
      <input className="sk-input" aria-label="ai fill table" placeholder="catalog.schema.table" value={fqn} onChange={(e) => setFqn(e.target.value)} />
      <button className="sk-btn" disabled={!fqn.trim() || gen.isPending || !!st.error} onClick={() => gen.mutate()}>Generate</button>
    </div>
  );
}

function Suggestions() {
  const qc = useQueryClient();
  const [schema, setSchema] = useState('');
  const [field, setField] = useState('');
  const [source, setSource] = useState('');
  const [minConf, setMinConf] = useState('');
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const params = {
    status: 'pending',
    schema: schema.trim() || undefined,
    field: field || undefined,
    source: source || undefined,
    min_confidence: minConf ? String(Number(minConf) / 100) : undefined,
  };
  const q = useQuery({
    queryKey: ['gov_tags', 'suggestions', 'pending', params],
    queryFn: () => api.get<Items<Suggestion>>(`${BASE}/suggestions`, params),
  });
  const done = () => {
    setPicked(new Set());
    qc.invalidateQueries({ queryKey: ['gov_tags'] });
  };
  const decide = useMutation({
    mutationFn: (a: { id: number; verb: 'accept' | 'reject' }) => api.post(`${BASE}/suggestions/${a.id}/${a.verb}`),
    onSuccess: done,
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const bulk = useMutation({
    mutationFn: (verb: 'accept' | 'reject') => api.post(`${BASE}/suggestions/bulk`, { ids: [...picked], verb }),
    onSuccess: done,
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const derive = useMutation({
    mutationFn: () => api.post<{ created: number }>(`${BASE}/suggestions/derive`, undefined, { schema: schema.trim() }),
    onSuccess: (r) => {
      pushToast(`${r.created} suggestion(s) derived`, 'success');
      done();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const rows = q.data?.items ?? [];
  const toggle = (id: number) =>
    setPicked((p) => {
      const n = new Set(p);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const schemaOk = schema.trim().split('.').length === 2;
  return (
    <>
      <div className="gt-form" data-testid="gt-sugg-filters">
        <input className="sk-input" aria-label="filter schema" placeholder="catalog.schema" value={schema} onChange={(e) => setSchema(e.target.value)} />
        <select className="sk-input" aria-label="filter field" value={field} onChange={(e) => setField(e.target.value)}>
          <option value="">all fields</option>
          {FIELD_OPTIONS.map((f) => <option key={f} value={f}>{f}</option>)}
        </select>
        <select className="sk-input" aria-label="filter source" value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="">all sources</option>
          {['inferred', 'ai', 'derived-review'].map((f) => <option key={f} value={f}>{f}</option>)}
        </select>
        <input className="sk-input" aria-label="min confidence" type="number" min={0} max={100} placeholder="min conf %" value={minConf} onChange={(e) => setMinConf(e.target.value)} />
        <button className="sk-btn" disabled={!schemaOk || derive.isPending} title="Propose team, on-call and support channel from owners and sibling tables in this schema" onClick={() => derive.mutate()}>
          Derive contacts
        </button>
        <button className="sk-btn sk-btn-primary" disabled={picked.size === 0 || bulk.isPending} onClick={() => bulk.mutate('accept')}>
          Accept selected ({picked.size})
        </button>
        <button className="sk-btn" disabled={picked.size === 0 || bulk.isPending} onClick={() => bulk.mutate('reject')}>Reject selected</button>
      </div>
      {q.isLoading ? <Spinner /> : q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : rows.length === 0 ? (
        <EmptyState title="No pending suggestions" />
      ) : (
        <table className="gt-hist" data-testid="gt-suggestions">
          <thead>
            <tr>
              <th><input type="checkbox" aria-label="select all" checked={picked.size === rows.length} onChange={(e) => setPicked(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())} /></th>
              <th>Object</th><th>Field</th><th>Suggested</th><th>Source</th><th>Confidence</th><th>Rationale</th><th />
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.id}>
                <td><input type="checkbox" aria-label={`select ${s.id}`} checked={picked.has(s.id)} onChange={() => toggle(s.id)} /></td>
                <td className="sk-mono">{s.fqn}</td>
                <td>{s.field}</td>
                <td>{s.value}</td>
                <td>{s.source}</td>
                <td>{s.confidence == null ? '' : `${Math.round(s.confidence * 100)}%`}</td>
                <td>{s.rationale}</td>
                <td>
                  <button className="sk-btn sk-btn-primary" onClick={() => decide.mutate({ id: s.id, verb: 'accept' })}>Accept</button>{' '}
                  <button className="sk-btn" onClick={() => decide.mutate({ id: s.id, verb: 'reject' })}>Reject</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

function TagSearch() {
  const [key, setKey] = useState('sensitivity');
  const [value, setValue] = useState('');
  const q = useQuery({
    queryKey: ['gov_tags', 'search', key, value],
    queryFn: () => api.get<Items<TagRow>>(`${BASE}/tags`, { key: key || undefined, value: value || undefined }),
  });
  return (
    <>
      <div className="gt-form">
        <input className="sk-input" aria-label="search key" placeholder="key" value={key} onChange={(e) => setKey(e.target.value)} />
        <input className="sk-input" aria-label="search value" placeholder="value" value={value} onChange={(e) => setValue(e.target.value)} />
      </div>
      {q.isLoading ? <Spinner /> : q.error ? <ErrorState error={q.error} /> : (
        <table className="gt-hist">
          <thead><tr><th>Object</th><th>Key</th><th>Value</th><th>Source</th></tr></thead>
          <tbody>
            {(q.data?.items ?? []).map((t) => (
              <tr key={t.id}><td className="sk-mono">{t.fqn}</td><td>{t.key}</td><td>{t.value}</td><td>{t.source}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export default function GovTagsPage() {
  return (
    <div>
      <PageHeader title="Tags and suggestions" subtitle="Review suggested tags and contacts, and search tagged objects." />
      <div className="gt-section"><h3>Suggestion queue</h3><AiFill /><Suggestions /></div>
      <div className="gt-section"><h3>Tag search</h3><TagSearch /></div>
    </div>
  );
}
