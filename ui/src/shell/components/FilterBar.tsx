import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';

export type FilterValue = Record<string, string>;
export interface FilterField {
  key: string;
  label: string;
  type?: 'text' | 'select' | 'date';
  options?: { value: string; label: string }[];
  placeholder?: string;
}
export interface FilterBarProps {
  fields: FilterField[];
  value: FilterValue;
  onChange: (value: FilterValue) => void;
}

export function FilterBar({ fields, value, onChange }: FilterBarProps) {
  const set = (key: string, v: string) => onChange({ ...value, [key]: v });
  return (
    <div className="sk-filterbar" role="search">
      {fields.map((f) => (
        <label key={f.key}>
          {f.label}
          {f.type === 'select' ? (
            <select className="sk-input" aria-label={f.label} value={value[f.key] ?? ''} onChange={(e) => set(f.key, e.target.value)}>
              <option value="">All</option>
              {(f.options ?? []).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          ) : (
            <input
              className="sk-input"
              aria-label={f.label}
              type={f.type === 'date' ? 'date' : 'text'}
              placeholder={f.placeholder}
              value={value[f.key] ?? ''}
              onChange={(e) => set(f.key, e.target.value)}
            />
          )}
        </label>
      ))}
    </div>
  );
}

/**
 * Filter state kept in the URL query string (needs a react-router context).
 * Empty values and values equal to the default are removed from the URL.
 */
export function useUrlFilters<T extends FilterValue>(defaults: T): [T, (next: Partial<T> | T) => void] {
  const [params, setParams] = useSearchParams();
  const defKey = JSON.stringify(defaults);
  const value = useMemo(() => {
    const out: FilterValue = { ...defaults };
    for (const k of Object.keys(defaults)) {
      const v = params.get(k);
      if (v != null) out[k] = v;
    }
    return out as T;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params, defKey]);
  const set = useCallback(
    (next: Partial<T> | T) => {
      setParams(
        (prev) => {
          const n = new URLSearchParams(prev);
          for (const [k, v] of Object.entries(next)) {
            if (v == null || v === '' || v === defaults[k]) n.delete(k);
            else n.set(k, String(v));
          }
          return n;
        },
        { replace: true },
      );
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [setParams, defKey],
  );
  return [value, set];
}
