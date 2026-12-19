import { useState, type FormEvent } from 'react';
import { api } from '../../shell/api';
import { MATCH_TYPES, useTeams, useWrite, type MatchType } from './model';

export type MappingDraft = { team?: string; match_type?: MatchType; pattern?: string; priority?: number };

/** Create a user/group/source/... -> team mapping. `fixedTeam` pins the team (used inside a team drawer). */
export function MappingForm({
  fixedTeam,
  initial,
  onDone,
}: {
  fixedTeam?: string;
  initial?: MappingDraft;
  onDone?: () => void;
}) {
  const teams = useTeams();
  const [team, setTeam] = useState(fixedTeam ?? initial?.team ?? '');
  const [matchType, setMatchType] = useState<MatchType>(initial?.match_type ?? 'user');
  const [pattern, setPattern] = useState(initial?.pattern ?? '');
  const [priority, setPriority] = useState(String(initial?.priority ?? 100));

  const create = useWrite(
    () =>
      api.post('/teams/mappings', {
        team: fixedTeam ?? team,
        match_type: matchType,
        pattern: pattern.trim(),
        priority: Number(priority) || 100,
      }),
    'Mapping added',
  );

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(undefined, {
      onSuccess: () => {
        setPattern('');
        onDone?.();
      },
    });
  };

  const names = teams.data?.items.map((t) => t.name) ?? [];
  const teamValue = fixedTeam ?? team;
  return (
    <form className="sk-row" onSubmit={submit} aria-label="new mapping">
      {!fixedTeam && (
        <select className="sk-input" aria-label="mapping team" value={team} onChange={(e) => setTeam(e.target.value)} required>
          <option value="">team...</option>
          {names.map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
      )}
      <select
        className="sk-input"
        aria-label="match type"
        value={matchType}
        onChange={(e) => setMatchType(e.target.value as MatchType)}
      >
        {MATCH_TYPES.map((m) => (
          <option key={m} value={m}>
            {m}
          </option>
        ))}
      </select>
      <input
        className="sk-input"
        aria-label="pattern"
        placeholder="pattern"
        value={pattern}
        onChange={(e) => setPattern(e.target.value)}
        required
      />
      <input
        className="sk-input"
        aria-label="priority"
        type="number"
        value={priority}
        onChange={(e) => setPriority(e.target.value)}
        style={{ width: 90 }}
      />
      <button type="submit" className="sk-btn" disabled={!pattern.trim() || !teamValue || create.isPending}>
        Add mapping
      </button>
    </form>
  );
}
