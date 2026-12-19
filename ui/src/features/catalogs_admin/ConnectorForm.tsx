import type { ConnectorField } from './model';

export interface ConnectorFormProps {
  fields: ConnectorField[];
  values: Record<string, string>;
  errors?: Record<string, string>;
  onChange: (key: string, value: string) => void;
  idPrefix?: string;
}

/** Dynamic form for one connector template. Secret fields render as password inputs. */
export function ConnectorForm({ fields, values, errors = {}, onChange, idPrefix = 'cf' }: ConnectorFormProps) {
  if (fields.length === 0) return <p className="sk-muted">This connector has no required properties.</p>;
  return (
    <div style={{ display: 'grid', gap: 10 }}>
      {fields.map((f) => {
        const id = `${idPrefix}-${f.key}`;
        const err = errors[f.key];
        return (
          <div key={f.key} style={{ display: 'grid', gap: 4 }}>
            <label htmlFor={id}>
              {f.label}
              {f.required ? ' *' : ''}
              <span className="sk-muted" style={{ marginLeft: 8, fontFamily: 'var(--font-mono)' }}>
                {f.key}
              </span>
              {f.secret && <span className="sk-muted"> (secret)</span>}
            </label>
            <input
              id={id}
              name={f.key}
              type={f.secret ? 'password' : 'text'}
              autoComplete="off"
              inputMode={f.type === 'int' || f.type === 'number' ? 'numeric' : undefined}
              value={values[f.key] ?? ''}
              aria-invalid={err ? true : undefined}
              aria-describedby={err ? `${id}-err` : undefined}
              onChange={(e) => onChange(f.key, e.target.value)}
              style={{ fontFamily: 'var(--font-mono)' }}
            />
            {err && (
              <span id={`${id}-err`} role="alert" style={{ color: 'var(--danger)' }}>
                {err}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}
