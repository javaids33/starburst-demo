import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, ErrorState, Spinner, errorMessage, pushToast } from '../../shell/components';
import {
  fetchPrefs,
  savePrefs,
  sameOverrides,
  withOverride,
  withoutOverride,
  type SessionPropertiesResponse,
} from './model';

const PREFS_KEY = ['settings', 'prefs'] as const;
const MAX_ROWS = 500;

export function SessionTab() {
  const qc = useQueryClient();
  const [q, setQ] = useState('');
  const [onlyOverridden, setOnlyOverridden] = useState(false);
  const [draft, setDraft] = useState<Record<string, string> | null>(null);

  const prefs = useQuery({ queryKey: PREFS_KEY, queryFn: fetchPrefs, retry: false });
  const props = useQuery({
    queryKey: ['settings', 'session-properties'],
    queryFn: () => api.get<SessionPropertiesResponse>('/settings/session-properties'),
    retry: false,
    staleTime: 60_000,
  });

  const saved = prefs.data?.session_defaults ?? {};
  const overrides = draft ?? saved;
  const dirty = draft !== null && !sameOverrides(draft, saved);

  const save = useMutation({
    mutationFn: (next: Record<string, string>) => savePrefs({ session_defaults: next }),
    onSuccess: (p) => {
      setDraft(null);
      qc.setQueryData(PREFS_KEY, p);
      pushToast('Session defaults saved', 'success');
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (props.data?.items ?? []).filter((p) => {
      if (onlyOverridden && !(p.name in overrides)) return false;
      if (!needle) return true;
      return p.name.toLowerCase().includes(needle) || p.description.toLowerCase().includes(needle);
    });
  }, [props.data, q, onlyOverridden, overrides]);

  if (props.isLoading || prefs.isLoading) return <Spinner label="Loading session properties" />;
  if (props.error) return <ErrorState error={props.error} onRetry={() => void props.refetch()} />;
  if (prefs.error) return <ErrorState error={prefs.error} onRetry={() => void prefs.refetch()} />;
  if (!props.data || props.data.items.length === 0) return <EmptyState title="No session properties reported by Trino" />;

  const setValue = (name: string, value: string) => setDraft(withOverride(overrides, name, value));
  const toggle = (name: string, on: boolean, fallback: string) =>
    setDraft(on ? withOverride(overrides, name, fallback) : withoutOverride(overrides, name));

  return (
    <div style={{ display: 'grid', gap: 12 }}>
      <p style={{ margin: 0 }}>
        Overrides are sent as session properties with every query this UI runs, including queries from the editor.
        {' '}
        {Object.keys(saved).length} saved, {Object.keys(overrides).length} in this form.
      </p>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <input
          type="search"
          aria-label="Filter session properties"
          placeholder="Filter by name or description"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          style={{ minWidth: 280 }}
        />
        <label>
          <input type="checkbox" checked={onlyOverridden} onChange={(e) => setOnlyOverridden(e.target.checked)} />{' '}
          Overridden only
        </label>
        <span style={{ color: 'var(--text-muted)' }}>
          {rows.length} shown{rows.length > MAX_ROWS ? `, first ${MAX_ROWS} listed` : ''}
        </span>
        <span style={{ flex: 1 }} />
        <button
          type="button"
          className="sk-btn"
          disabled={save.isPending || Object.keys(overrides).length === 0}
          onClick={() => setDraft({})}
        >
          Clear overrides
        </button>
        <button
          type="button"
          className="sk-btn primary"
          disabled={!dirty || save.isPending}
          onClick={() => save.mutate(overrides)}
        >
          Save session defaults
        </button>
      </div>
      <div style={{ maxHeight: 560, overflow: 'auto', border: '1px solid var(--border)' }}>
        <table className="sk-table" style={{ width: '100%' }}>
          <thead>
            <tr>
              <th style={{ textAlign: 'left' }}>Override</th>
              <th style={{ textAlign: 'left' }}>Name</th>
              <th style={{ textAlign: 'left' }}>Value</th>
              <th style={{ textAlign: 'left' }}>Default</th>
              <th style={{ textAlign: 'left' }}>Type</th>
              <th style={{ textAlign: 'left' }}>Description</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, MAX_ROWS).map((p) => {
              const on = p.name in overrides;
              return (
                <tr key={p.name}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Override ${p.name}`}
                      checked={on}
                      onChange={(e) => toggle(p.name, e.target.checked, p.value)}
                    />
                  </td>
                  <td>
                    <code>{p.name}</code>
                  </td>
                  <td>
                    {on ? (
                      <input
                        type="text"
                        aria-label={`Value of ${p.name}`}
                        value={overrides[p.name]}
                        onChange={(e) => setValue(p.name, e.target.value)}
                      />
                    ) : (
                      <span>{p.value}</span>
                    )}
                  </td>
                  <td>{p.default}</td>
                  <td>{p.type}</td>
                  <td>{p.description}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
