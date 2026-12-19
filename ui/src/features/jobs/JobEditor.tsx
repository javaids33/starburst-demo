import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { api } from '../../shell/api';
import { MonacoSql, errorMessage, pushToast } from '../../shell/components';
import { BASE, MAX_STATEMENTS, kvFromMap, kvToMap, nextKey, type KV } from './shared';
import type { Job, JobSpec, JobVersion, Statement } from './api';

type EditStmt =
  | { key: number; kind: 'sql'; sql: string }
  | { key: number; kind: 'action'; action: string; argsText: string };

type SaveResult = Job & { warnings?: unknown[] };

function fromVersion(v: JobVersion | undefined): EditStmt[] {
  const list = v?.statements ?? [];
  if (list.length === 0) return [{ key: nextKey(), kind: 'sql', sql: '' }];
  return list.map((s: Statement): EditStmt =>
    s.kind === 'sql'
      ? { key: nextKey(), kind: 'sql', sql: s.sql }
      : { key: nextKey(), kind: 'action', action: s.action, argsText: JSON.stringify(s.args ?? {}, null, 2) },
  );
}

const toInt = (label: string, raw: string): number => {
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 0) throw new Error(`${label} must be a whole number >= 0`);
  return n;
};

const warningText = (w: unknown): string =>
  typeof w === 'string' ? w : (w as { message?: string } | null)?.message ?? JSON.stringify(w);

/** Create (no job) or edit (new version on save). Read-only for generated jobs. */
export function JobEditor({ job, version }: { job?: Job; version?: JobVersion }) {
  const nav = useNavigate();
  const qc = useQueryClient();
  const readOnly = !!job?.generated;

  const [name, setName] = useState(job?.name ?? '');
  const [team, setTeam] = useState(job?.team ?? '');
  const [owner, setOwner] = useState(job?.owner ?? '');
  const [description, setDescription] = useState(job?.description ?? '');
  const [enabled, setEnabled] = useState(job?.enabled ?? true);
  const [retries, setRetries] = useState(String(job?.retries ?? 1));
  const [backoff, setBackoff] = useState(String(job?.retry_backoff_s ?? 30));
  const [timeoutS, setTimeoutS] = useState(String(job?.timeout_s ?? 3600));
  const [catalog, setCatalog] = useState(job?.catalog ?? '');
  const [schema, setSchema] = useState(job?.schema_name ?? '');
  const [stmts, setStmts] = useState<EditStmt[]>(() => fromVersion(version));
  const [params, setParams] = useState<KV[]>(() => kvFromMap(version?.params));
  const [session, setSession] = useState<KV[]>(() => kvFromMap(version?.session));
  const [error, setError] = useState<string | null>(null);

  const update = (i: number, patch: Partial<EditStmt>) =>
    setStmts((list) => list.map((s, j) => (j === i ? ({ ...s, ...patch } as EditStmt) : s)));
  const move = (i: number, d: number) =>
    setStmts((list) => {
      const j = i + d;
      if (j < 0 || j >= list.length) return list;
      const next = [...list];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });
  const remove = (i: number) => setStmts((list) => list.filter((_, j) => j !== i));
  const add = (kind: 'sql' | 'action') =>
    setStmts((list) =>
      list.length >= MAX_STATEMENTS
        ? list
        : [
            ...list,
            kind === 'sql'
              ? { key: nextKey(), kind: 'sql', sql: '' }
              : { key: nextKey(), kind: 'action', action: '', argsText: '{}' },
          ],
    );

  const buildSpec = (): JobSpec => {
    const n = name.trim();
    if (!n) throw new Error('Name is required');
    if (stmts.length === 0) throw new Error('At least one statement is required');
    if (stmts.length > MAX_STATEMENTS) throw new Error(`At most ${MAX_STATEMENTS} statements are allowed`);
    const statements: Statement[] = stmts.map((s, i): Statement => {
      if (s.kind === 'sql') {
        if (!s.sql.trim()) throw new Error(`Statement ${i + 1} is empty`);
        return { kind: 'sql', sql: s.sql };
      }
      if (!s.action.trim()) throw new Error(`Statement ${i + 1} needs an action name`);
      let args: Record<string, unknown>;
      try {
        const parsed: unknown = s.argsText.trim() ? JSON.parse(s.argsText) : {};
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('not an object');
        args = parsed as Record<string, unknown>;
      } catch {
        throw new Error(`Statement ${i + 1} args must be a JSON object`);
      }
      return { kind: 'action', action: s.action.trim(), args };
    });
    const orNull = (s: string) => s.trim() || null;
    return {
      name: n,
      team: orNull(team),
      owner: orNull(owner),
      description: orNull(description),
      enabled,
      retries: toInt('Retries', retries),
      retry_backoff_s: toInt('Retry backoff', backoff),
      timeout_s: toInt('Timeout', timeoutS),
      catalog: orNull(catalog),
      schema_name: orNull(schema),
      labels: job?.labels ?? {},
      statements,
      params: kvToMap(params),
      session: kvToMap(session),
    };
  };

  const save = useMutation({
    mutationFn: (spec: JobSpec) =>
      job ? api.put<SaveResult>(`/jobs/jobs/${job.id}`, spec) : api.post<SaveResult>('/jobs/jobs', spec),
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['jobs'] });
      const warnings = (res.warnings ?? []).map(warningText);
      if (job) {
        pushToast(`Saved as version ${res.current_version}`, 'success');
        for (const w of warnings) pushToast(`Lint: ${w}`, 'warn', 8000);
      } else {
        pushToast(`Created job ${res.name}`, 'success');
        nav(`${BASE}/${res.id}`);
      }
    },
    onError: (e) => setError(errorMessage(e)),
  });

  const onSave = () => {
    setError(null);
    let spec: JobSpec;
    try {
      spec = buildSpec();
    } catch (e) {
      setError(errorMessage(e));
      return;
    }
    save.mutate(spec);
  };

  const dis = readOnly || save.isPending;

  return (
    <div className="jobs-editor">
      {readOnly && <div className="jobs-note">Generated job: read-only. Edit the source that generates it.</div>}
      {error && (
        <div className="jobs-error" role="alert">
          {error}
        </div>
      )}

      <div className="jobs-grid">
        <label>
          Name
          <input aria-label="Name" value={name} disabled={dis || !!job} onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          Team
          <input aria-label="Team" value={team} disabled={dis} onChange={(e) => setTeam(e.target.value)} />
        </label>
        <label>
          Owner
          <input aria-label="Owner" value={owner} disabled={dis} onChange={(e) => setOwner(e.target.value)} />
        </label>
        <label>
          Catalog
          <input aria-label="Catalog" value={catalog} disabled={dis} onChange={(e) => setCatalog(e.target.value)} />
        </label>
        <label>
          Schema
          <input aria-label="Schema" value={schema} disabled={dis} onChange={(e) => setSchema(e.target.value)} />
        </label>
        <label>
          Retries
          <input aria-label="Retries" type="number" min={0} value={retries} disabled={dis} onChange={(e) => setRetries(e.target.value)} />
        </label>
        <label>
          Retry backoff (s)
          <input aria-label="Retry backoff" type="number" min={0} value={backoff} disabled={dis} onChange={(e) => setBackoff(e.target.value)} />
        </label>
        <label>
          Timeout (s)
          <input aria-label="Timeout" type="number" min={0} value={timeoutS} disabled={dis} onChange={(e) => setTimeoutS(e.target.value)} />
        </label>
        <label className="jobs-wide">
          Description
          <input aria-label="Description" value={description} disabled={dis} onChange={(e) => setDescription(e.target.value)} />
        </label>
        <label className="jobs-check">
          <input type="checkbox" aria-label="Enabled" checked={enabled} disabled={dis} onChange={(e) => setEnabled(e.target.checked)} />
          Enabled
        </label>
      </div>

      <h3 className="jobs-h">Statements ({stmts.length}/{MAX_STATEMENTS})</h3>
      {stmts.map((s, i) => (
        <div className="jobs-stmt" key={s.key} data-testid="statement">
          <div className="jobs-stmt-head">
            <strong>#{i + 1}</strong>
            <span className="sk-muted">{s.kind}</span>
            <span className="jobs-spacer" />
            <button type="button" className="sk-btn" aria-label={`Move statement ${i + 1} up`} disabled={dis || i === 0} onClick={() => move(i, -1)}>
              Up
            </button>
            <button
              type="button"
              className="sk-btn"
              aria-label={`Move statement ${i + 1} down`}
              disabled={dis || i === stmts.length - 1}
              onClick={() => move(i, 1)}
            >
              Down
            </button>
            <button type="button" className="sk-btn" aria-label={`Remove statement ${i + 1}`} disabled={dis || stmts.length === 1} onClick={() => remove(i)}>
              Remove
            </button>
          </div>
          {s.kind === 'sql' ? (
            <MonacoSql value={s.sql} height={150} readOnly={dis} onChange={(v) => update(i, { sql: v })} />
          ) : (
            <div className="jobs-grid">
              <label>
                Action
                <input aria-label={`Action ${i + 1}`} value={s.action} disabled={dis} onChange={(e) => update(i, { action: e.target.value })} />
              </label>
              <label className="jobs-wide">
                Args (JSON object)
                <textarea aria-label={`Args ${i + 1}`} rows={3} value={s.argsText} disabled={dis} onChange={(e) => update(i, { argsText: e.target.value })} />
              </label>
            </div>
          )}
        </div>
      ))}
      <div className="jobs-row">
        <button type="button" className="sk-btn" disabled={dis || stmts.length >= MAX_STATEMENTS} onClick={() => add('sql')}>
          Add SQL statement
        </button>
        <button type="button" className="sk-btn" disabled={dis || stmts.length >= MAX_STATEMENTS} onClick={() => add('action')}>
          Add action
        </button>
      </div>

      <div className="jobs-cols">
        <KvTable title="Params" rows={params} disabled={dis} onChange={setParams} keyLabel="Param name" />
        <KvTable title="Session" rows={session} disabled={dis} onChange={setSession} keyLabel="Session property" />
      </div>

      <div className="jobs-row">
        <button type="button" className="sk-btn jobs-primary" disabled={dis} onClick={onSave}>
          {save.isPending ? 'Saving...' : job ? 'Save as new version' : 'Create job'}
        </button>
      </div>
    </div>
  );
}

function KvTable({
  title,
  rows,
  disabled,
  onChange,
  keyLabel,
}: {
  title: string;
  rows: KV[];
  disabled: boolean;
  onChange: (rows: KV[]) => void;
  keyLabel: string;
}) {
  const set = (key: number, patch: Partial<KV>) => onChange(rows.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  return (
    <div>
      <h3 className="jobs-h">{title}</h3>
      <table className="jobs-kv">
        <tbody>
          {rows.map((r) => (
            <tr key={r.key}>
              <td>
                <input aria-label={`${keyLabel} ${rows.indexOf(r) + 1}`} value={r.k} disabled={disabled} onChange={(e) => set(r.key, { k: e.target.value })} />
              </td>
              <td>
                <input aria-label={`${title} value ${rows.indexOf(r) + 1}`} value={r.v} disabled={disabled} onChange={(e) => set(r.key, { v: e.target.value })} />
              </td>
              <td>
                <button type="button" className="sk-btn" disabled={disabled} onClick={() => onChange(rows.filter((x) => x.key !== r.key))}>
                  Remove
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" className="sk-btn" disabled={disabled} onClick={() => onChange([...rows, { key: nextKey(), k: '', v: '' }])}>
        Add {title.toLowerCase().replace(/s$/, '')}
      </button>
    </div>
  );
}
