import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, ErrorState, PageHeader, Spinner, errorMessage, pushToast } from '../../shell/components';
import './gov_tags.css';
import { BASE, type Items, type Suggestion, type TagRow } from './hooks';

function Suggestions() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ['gov_tags', 'suggestions', 'pending'],
    queryFn: () => api.get<Items<Suggestion>>(`${BASE}/suggestions`, { status: 'pending' }),
  });
  const decide = useMutation({
    mutationFn: (a: { id: number; verb: 'accept' | 'reject' }) => api.post(`${BASE}/suggestions/${a.id}/${a.verb}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['gov_tags'] }),
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const rows = q.data?.items ?? [];
  if (rows.length === 0) return <EmptyState title="No pending suggestions" />;
  return (
    <table className="gt-hist" data-testid="gt-suggestions">
      <thead>
        <tr><th>Object</th><th>Field</th><th>Suggested</th><th>Source</th><th>Confidence</th><th>Rationale</th><th /></tr>
      </thead>
      <tbody>
        {rows.map((s) => (
          <tr key={s.id}>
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
      <div className="gt-section"><h3>Suggestion queue</h3><Suggestions /></div>
      <div className="gt-section"><h3>Tag search</h3><TagSearch /></div>
    </div>
  );
}
