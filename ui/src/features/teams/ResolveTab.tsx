import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { ErrorState, KeyValueList } from '../../shell/components';

type Input = { user: string; groups: string; tags: string; source: string; catalog: string; client_info: string };
type Result = { user: string; team: string };

const EMPTY: Input = { user: '', groups: '', tags: '', source: '', catalog: '', client_info: '' };

export default function ResolveTab() {
  const [input, setInput] = useState<Input>(EMPTY);
  const [query, setQuery] = useState<Input | null>(null);
  const set = (k: keyof Input) => (e: { target: { value: string } }) => setInput({ ...input, [k]: e.target.value });

  const result = useQuery({
    queryKey: ['teams', 'resolve', query],
    enabled: !!query,
    queryFn: () =>
      api.get<Result>('/teams/resolve', {
        user: query!.user.trim(),
        groups: query!.groups.trim() || null,
        tags: query!.tags.trim() || null,
        source: query!.source.trim() || null,
        catalog: query!.catalog.trim() || null,
        client_info: query!.client_info.trim() || null,
      }),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setQuery({ ...input });
  };

  return (
    <div>
      <p className="sk-muted">
        Tester for the resolution order: tag team:&lt;name&gt; beats mapping, mapping beats membership, otherwise Unassigned.
      </p>
      <form onSubmit={submit} aria-label="resolve form">
        <label>
          User
          <input className="sk-input" aria-label="user" value={input.user} onChange={set('user')} required />
        </label>
        <label>
          Groups (comma separated)
          <input className="sk-input" aria-label="groups" value={input.groups} onChange={set('groups')} />
        </label>
        <label>
          Client tags (comma separated)
          <input className="sk-input" aria-label="tags" value={input.tags} onChange={set('tags')} />
        </label>
        <label>
          Source
          <input className="sk-input" aria-label="source" value={input.source} onChange={set('source')} />
        </label>
        <label>
          Catalog
          <input className="sk-input" aria-label="catalog" value={input.catalog} onChange={set('catalog')} />
        </label>
        <label>
          Client info (JSON)
          <input className="sk-input" aria-label="client info" value={input.client_info} onChange={set('client_info')} />
        </label>
        <button type="submit" className="sk-btn sk-btn-primary" disabled={!input.user.trim()}>
          Resolve
        </button>
      </form>
      {result.error && <ErrorState error={result.error} />}
      {result.data && (
        <KeyValueList items={[{ label: 'User', value: result.data.user }, { label: 'Team', value: result.data.team }]} />
      )}
    </div>
  );
}
