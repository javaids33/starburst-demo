import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { TableCtx } from '../../shell/extensions';
import { ErrorState, Spinner, errorMessage, pushToast } from '../../shell/components';
import './gov_tags.css';
import {
  BASE, CONTACT_FIELDS, keys, objectPath, tableFqn, useEffective,
  type ContactField, type HistoryRow, type Items, type TagRow,
} from './hooks';

const LABEL: Record<ContactField, string> = {
  owner: 'Owner', team: 'Team', oncall: 'On-call', support_channel: 'Support channel',
};
const SENS = ['pii', 'restricted', 'internal', 'public'];

function Contacts({ fqn }: { fqn: string }) {
  const qc = useQueryClient();
  const eff = useEffective(fqn);
  const [draft, setDraft] = useState<Partial<Record<ContactField, string>>>({});
  const save = useMutation({
    mutationFn: (body: Partial<Record<ContactField, string | null>>) => api.put(objectPath(fqn, 'contacts'), body),
    onSuccess: () => {
      setDraft({});
      qc.invalidateQueries({ queryKey: ['gov_tags'] });
      pushToast('Contacts saved', 'success');
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  if (eff.isLoading) return <Spinner />;
  if (eff.error) return <ErrorState error={eff.error} />;
  const contacts = eff.data?.contacts ?? {};
  const valueOf = (f: ContactField) => draft[f] ?? (contacts[f]?.inherited_from === fqn ? contacts[f]?.value : '') ?? '';
  const dirty = Object.keys(draft).length > 0;
  return (
    <div className="gt-grid" data-testid="gt-contacts">
      {CONTACT_FIELDS.map((f) => {
        const e = contacts[f];
        const own = e?.inherited_from === fqn;
        return (
          <FieldRow key={f} f={f} own={own} inheritedFrom={e && !own ? e.inherited_from : null} inheritedValue={e && !own ? e.value : null}
            value={valueOf(f)} onChange={(v) => setDraft((d) => ({ ...d, [f]: v }))} />
        );
      })}
      <span />
      <span />
      <button
        className="sk-btn sk-btn-primary"
        disabled={!dirty || save.isPending}
        onClick={() => save.mutate(Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, v === '' ? null : v])))}
      >
        Save contacts
      </button>
    </div>
  );
}

function FieldRow(p: {
  f: ContactField; own: boolean; inheritedFrom: string | null; inheritedValue: string | null;
  value: string; onChange: (v: string) => void;
}) {
  return (
    <>
      <label htmlFor={`gt-${p.f}`}>{LABEL[p.f]}</label>
      <input
        id={`gt-${p.f}`}
        className="sk-input"
        value={p.value}
        placeholder={p.inheritedValue ?? ''}
        onChange={(e) => p.onChange(e.target.value)}
      />
      {p.inheritedFrom ? (
        <span className="sk-badge gt-inherited" data-testid={`gt-inherited-${p.f}`} title={p.inheritedValue ?? ''}>
          inherited from {p.inheritedFrom}
        </span>
      ) : (
        <span className="sk-badge">{p.own ? 'set here' : 'unset'}</span>
      )}
    </>
  );
}

function Tags({ fqn }: { fqn: string }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: keys.tags(fqn),
    queryFn: () => api.get<Items<TagRow>>(objectPath(fqn, 'tags')),
  });
  const [k, setK] = useState('');
  const [v, setV] = useState('');
  const refresh = () => qc.invalidateQueries({ queryKey: ['gov_tags'] });
  const add = useMutation({
    mutationFn: () => api.put(objectPath(fqn, 'tags'), { key: k.trim(), value: v.trim() }),
    onSuccess: () => {
      setK('');
      setV('');
      refresh();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const del = useMutation({
    mutationFn: (key: string) => api.del(objectPath(fqn, 'tags'), { key }),
    onSuccess: refresh,
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} />;
  return (
    <>
      <div className="gt-chips" data-testid="gt-tags">
        {(q.data?.items ?? []).length === 0 && <span className="sk-muted">No tags on this table.</span>}
        {q.data?.items.map((t) => (
          <span key={t.key} className="sk-badge gt-chip gt-sens" data-sens={t.key === 'sensitivity' ? t.value : ''} title={`source: ${t.source}`}>
            {t.key}: {t.value}
            <button aria-label={`remove ${t.key}`} onClick={() => del.mutate(t.key)}>
              x
            </button>
          </span>
        ))}
      </div>
      <form
        className="gt-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (k.trim()) add.mutate();
        }}
      >
        <input className="sk-input" aria-label="tag key" list="gt-keys" placeholder="key (sensitivity, domain, tier...)" value={k} onChange={(e) => setK(e.target.value)} />
        <datalist id="gt-keys">
          {['sensitivity', 'domain', 'tier', 'description'].map((x) => <option key={x} value={x} />)}
        </datalist>
        {k === 'sensitivity' ? (
          <select aria-label="tag value" value={v} onChange={(e) => setV(e.target.value)}>
            <option value="">select...</option>
            {SENS.map((s) => <option key={s}>{s}</option>)}
          </select>
        ) : (
          <input className="sk-input" aria-label="tag value" placeholder="value" value={v} onChange={(e) => setV(e.target.value)} />
        )}
        <button className="sk-btn" type="submit" disabled={!k.trim() || add.isPending}>Add tag</button>
      </form>
    </>
  );
}

function History({ fqn }: { fqn: string }) {
  const q = useQuery({
    queryKey: keys.history(fqn),
    queryFn: () => api.get<Items<HistoryRow>>(`${BASE}/history`, { fqn }),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} />;
  const rows = q.data?.items ?? [];
  if (rows.length === 0) return <span className="sk-muted">No changes recorded.</span>;
  return (
    <table className="gt-hist" data-testid="gt-history">
      <thead>
        <tr><th>When</th><th>Key</th><th>Change</th><th>By</th><th>Source</th></tr>
      </thead>
      <tbody>
        {rows.slice(0, 50).map((h) => (
          <tr key={h.id}>
            <td>{new Date(h.ts).toLocaleString()}</td>
            <td className="sk-mono">{h.key}</td>
            <td>{h.old_value ?? '(none)'} {'->'} {h.new_value ?? '(none)'}</td>
            <td>{h.actor}</td>
            <td>{h.source}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function TagsTab({ table }: { table: TableCtx }) {
  const fqn = tableFqn(table);
  return (
    <div data-testid="gt-tab">
      <div className="gt-section"><h3>Tags</h3><Tags fqn={fqn} /></div>
      <div className="gt-section"><h3>Contacts</h3><Contacts fqn={fqn} /></div>
      <div className="gt-section"><h3>History</h3><History fqn={fqn} /></div>
    </div>
  );
}
