import { useEffect, useState } from 'react';
import { runSql } from '../trino';

export type FqnLevel = 'catalog' | 'schema' | 'table' | 'column';
export interface FqnPickerProps {
  /** dot-joined, lowercase, e.g. 'iceberg.sales.orders' */
  value: string;
  onChange: (value: string) => void;
  level: FqnLevel;
}

const LEVELS: FqnLevel[] = ['catalog', 'schema', 'table', 'column'];
const ident = (s: string) => `"${s.replace(/"/g, '""')}"`;
const lit = (s: string) => `'${s.replace(/'/g, "''")}'`;

/** SQL listing the children of `parts` (the already-chosen leading segments). */
export function childrenSql(level: FqnLevel, parts: string[]): string {
  const [c, s, t] = parts;
  switch (level) {
    case 'catalog':
      return 'SELECT catalog_name FROM system.metadata.catalogs ORDER BY 1';
    case 'schema':
      return `SELECT schema_name FROM ${ident(c)}.information_schema.schemata ORDER BY 1`;
    case 'table':
      return `SELECT table_name FROM ${ident(c)}.information_schema.tables WHERE table_schema = ${lit(s)} ORDER BY 1`;
    default:
      return `SELECT column_name FROM ${ident(c)}.information_schema.columns WHERE table_schema = ${lit(s)} AND table_name = ${lit(t)} ORDER BY ordinal_position`;
  }
}

function Select({ level, parts, selected, onPick }: { level: FqnLevel; parts: string[]; selected: string; onPick: (v: string) => void }) {
  const [options, setOptions] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const key = parts.join('.');
  useEffect(() => {
    let live = true;
    setError(null);
    runSql(childrenSql(level, parts), { source: 'console-ui', maxRows: 1000 })
      .then((r) => {
        if (!live) return;
        if (r.error) setError(String(r.error));
        setOptions(r.rows.map((row) => String(row[0]).toLowerCase()));
      })
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [level, key]);
  const opts = selected && !options.includes(selected) ? [selected, ...options] : options;
  return (
    <select className="sk-input" aria-label={level} value={selected} title={error ?? undefined} onChange={(e) => onPick(e.target.value)}>
      <option value="">{error ? `(${level}: error)` : `Select ${level}...`}</option>
      {opts.map((o) => (
        <option key={o} value={o}>
          {o}
        </option>
      ))}
    </select>
  );
}

export function FqnPicker({ value, onChange, level }: FqnPickerProps) {
  const depth = LEVELS.indexOf(level) + 1;
  const parts = value ? value.split('.') : [];
  const pick = (i: number, v: string) => onChange(v ? [...parts.slice(0, i), v].join('.') : parts.slice(0, i).join('.'));
  return (
    <div className="sk-fqn" data-testid="fqn-picker">
      {LEVELS.slice(0, depth).map((lv, i) => {
        if (i > 0 && !parts[i - 1]) return null;
        return <Select key={lv} level={lv} parts={parts.slice(0, i)} selected={parts[i] ?? ''} onPick={(v) => pick(i, v)} />;
      })}
    </div>
  );
}
