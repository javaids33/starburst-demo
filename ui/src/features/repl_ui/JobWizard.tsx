import { useEffect, useState } from 'react';
import { CronInput, Modal, pushToast } from '../../shell/components';
import { runSql } from '../../shell/trino';
import { replApi, useCatalogs, useWrite } from './api';
import { CRON_PRESETS, isJdbc, probeSql, toJobBody, validateWizard, type ReplJob, type WizardState } from './model';

const EMPTY: WizardState = { name: '', source: '', table: '', mode: 'incremental', pk: [], cursor: '', targetSchema: '', targetTable: '', cron: '' };
const lit = (s: string) => `'${s.replace(/'/g, "''")}'`;

const ident = (s: string) => `"${s.replace(/"/g, '""')}"`;

function useList(sql: string | null): string[] {
  const [items, setItems] = useState<string[]>([]);
  useEffect(() => {
    if (!sql) {
      setItems([]);
      return;
    }
    let live = true;
    runSql(sql, { source: 'console-ui', maxRows: 1000 })
      .then((r) => live && setItems(r.error ? [] : r.rows.map((x) => String(x[0]).toLowerCase())))
      .catch(() => live && setItems([]));
    return () => {
      live = false;
    };
  }, [sql]);
  return items;
}

/** Schema and table pickers scoped to the chosen source catalog only. */
function SourceTablePicker({ source, value, onChange }: { source: string; value: string; onChange: (fqn: string) => void }) {
  const [, schema = '', table = ''] = value.split('.');
  const schemas = useList(`SELECT schema_name FROM ${ident(source)}.information_schema.schemata ORDER BY 1`);
  const tables = useList(schema ? `SELECT table_name FROM ${ident(source)}.information_schema.tables WHERE table_schema = ${lit(schema)} ORDER BY 1` : null);
  return (
    <span style={{ display: 'inline-flex', gap: 6 }}>
      <select className="sk-input" aria-label="Source schema" value={schema} onChange={(e) => onChange(e.target.value ? `${source}.${e.target.value}` : '')}>
        <option value="">Select schema...</option>
        {schemas.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
      {schema && (
        <select className="sk-input" aria-label="Source table name" value={table} onChange={(e) => onChange(e.target.value ? `${source}.${schema}.${e.target.value}` : `${source}.${schema}`)}>
          <option value="">Select table...</option>
          {tables.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      )}
    </span>
  );
}

function useColumns(table: string): string[] {
  const [cols, setCols] = useState<string[]>([]);
  useEffect(() => {
    const [c, s, t] = table.split('.');
    if (!c || !s || !t) {
      setCols([]);
      return;
    }
    let live = true;
    runSql(
      `SELECT column_name FROM "${c}".information_schema.columns WHERE table_schema = ${lit(s)} AND table_name = ${lit(t)} ORDER BY ordinal_position`,
      { source: 'console-ui', maxRows: 1000 },
    )
      .then((r) => live && setCols(r.rows.map((x) => String(x[0]).toLowerCase())))
      .catch(() => live && setCols([]));
    return () => {
      live = false;
    };
  }, [table]);
  return cols;
}

export default function JobWizard({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [s, setS] = useState<WizardState>(EMPTY);
  const [custom, setCustom] = useState(false);
  const catalogs = useCatalogs();
  const columns = useColumns(s.table);
  const sources = (catalogs.data ?? []).filter((c) => isJdbc(c.connector));
  const set = (p: Partial<WizardState>) => setS((x) => ({ ...x, ...p }));
  const error = validateWizard(s);

  const create = useWrite(async (w: WizardState) => {
    let probeError: string | null = null;
    try {
      const r = await runSql(probeSql(w.table), { source: 'console-ui', maxRows: 1 });
      if (r.error) probeError = typeof r.error === 'string' ? r.error : (r.error as { message?: string }).message ?? 'query failed';
    } catch (e) {
      probeError = e instanceof Error ? e.message : String(e);
    }
    const job = (await replApi.createJob(toJobBody(w))) as ReplJob;
    if (probeError) pushToast(`Warning: the source table cannot be read, runs will fail: ${probeError}`, 'warn', 10000);
    if (w.cron) await replApi.createSchedule(job, w.cron);
    setS(EMPTY);
    onClose();
  }, (w) => `Created replication job ${w.name}`);

  const pickSource = (source: string) => set({ source, table: '', pk: [], cursor: '' });
  const pickTable = (table: string) => {
    const [, schema, t] = table.split('.');
    set({ table, pk: [], cursor: '', targetSchema: s.targetSchema || schema || '', targetTable: t ?? '' });
  };
  const presetValue = CRON_PRESETS.some((p) => p.value === s.cron) && !custom ? s.cron : '__custom';

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New replication job"
      width={640}
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onClose}>Cancel</button>
          <button type="button" className="sk-btn sk-btn-primary" disabled={!!error || create.isPending} title={error ?? undefined} onClick={() => create.mutate(s)}>
            Create job
          </button>
        </>
      }
    >
      <div style={{ display: 'grid', gap: 10 }}>
        <label>
          Name <input className="sk-input" aria-label="Job name" value={s.name} onChange={(e) => set({ name: e.target.value })} />
        </label>
        <label>
          Source{' '}
          <select className="sk-input" aria-label="Source catalog" value={s.source} onChange={(e) => pickSource(e.target.value)}>
            <option value="">Select source...</option>
            {sources.map((c) => (
              <option key={c.name} value={c.name}>{c.name}</option>
            ))}
          </select>
        </label>
        {s.source && (
          <div>
            Source table <SourceTablePicker source={s.source} value={s.table} onChange={pickTable} />
          </div>
        )}
        <label>
          Mode{' '}
          <select className="sk-input" aria-label="Mode" value={s.mode} onChange={(e) => set({ mode: e.target.value as WizardState['mode'] })}>
            <option value="incremental">incremental (watermark MERGE)</option>
            <option value="full">full (replace)</option>
          </select>
        </label>
        <fieldset>
          <legend>Primary key columns{s.mode === 'full' ? ' (optional)' : ''}</legend>
          {s.pk.length === 0 && <div className="sk-muted" role="note">Without a primary key, reconcile "keys" mode is unavailable (counts only).</div>}
          {columns.length === 0 && <span className="sk-muted">Pick a source table first</span>}
          {columns.map((c) => (
            <label key={c} style={{ marginRight: 12 }}>
              <input
                type="checkbox"
                aria-label={`pk ${c}`}
                checked={s.pk.includes(c)}
                onChange={(e) => set({ pk: e.target.checked ? [...s.pk, c] : s.pk.filter((x) => x !== c) })}
              />{' '}
              {c}
            </label>
          ))}
        </fieldset>
        {s.mode === 'incremental' && (
          <label>
            Cursor column{' '}
            <select className="sk-input" aria-label="Cursor column" value={s.cursor} onChange={(e) => set({ cursor: e.target.value })}>
              <option value="">Select column...</option>
              {columns.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </label>
        )}
        <div style={{ display: 'flex', gap: 8 }}>
          <label>
            Target schema (iceberg){' '}
            <input className="sk-input" aria-label="Target schema" value={s.targetSchema} onChange={(e) => set({ targetSchema: e.target.value })} />
          </label>
          <label>
            Target table <input className="sk-input" aria-label="Target table" value={s.targetTable} onChange={(e) => set({ targetTable: e.target.value })} />
          </label>
        </div>
        <label>
          Schedule{' '}
          <select
            className="sk-input"
            aria-label="Schedule preset"
            value={presetValue}
            onChange={(e) => {
              if (e.target.value === '__custom') {
                setCustom(true);
                set({ cron: s.cron || '0 * * * *' });
              } else {
                setCustom(false);
                set({ cron: e.target.value });
              }
            }}
          >
            {CRON_PRESETS.map((p) => (
              <option key={p.label} value={p.value}>{p.label}</option>
            ))}
            <option value="__custom">Custom...</option>
          </select>
        </label>
        {custom && <CronInput value={s.cron} onChange={(cron) => set({ cron })} />}
        {error && s.name && <div className="sk-muted" role="note">{error}</div>}
      </div>
    </Modal>
  );
}
