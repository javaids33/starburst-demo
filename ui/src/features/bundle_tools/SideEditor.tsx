import { parseList, type SideChoice, type ExportHistoryItem } from './model';

export function SideEditor({
  label,
  value,
  onChange,
  exports,
}: {
  label: string;
  value: SideChoice;
  onChange: (v: SideChoice) => void;
  exports: ExportHistoryItem[];
}) {
  const id = label.toLowerCase();
  return (
    <div className="bt-card bt-col">
      <h3>{label}</h3>
      <label className="bt-field">
        Source
        <select
          aria-label={`${id} source`}
          value={value.kind}
          onChange={(e) =>
            onChange(
              e.target.value === 'live'
                ? { kind: 'live', providers: [], schemas: [] }
                : { kind: 'export', exportId: exports[0]?.id ?? '' },
            )
          }
        >
          <option value="export">Stored export</option>
          <option value="live">Live export (this environment, not stored)</option>
        </select>
      </label>
      {value.kind === 'export' ? (
        <label className="bt-field">
          Export
          <select aria-label={`${id} export`} value={value.exportId} onChange={(e) => onChange({ kind: 'export', exportId: e.target.value })}>
            <option value="">Choose an export</option>
            {exports.map((x) => (
              <option key={x.id} value={x.id}>
                {`${x.created_at.slice(0, 19).replace('T', ' ')} ${x.sha256.slice(0, 12)} ${x.actor}`}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <>
          <label className="bt-field">
            Providers (blank for all)
            <input
              aria-label={`${id} providers`}
              defaultValue={value.providers.join(', ')}
              onBlur={(e) => onChange({ ...value, providers: parseList(e.target.value) })}
            />
          </label>
          <label className="bt-field">
            Schemas (catalog.schema, blank for none)
            <input
              aria-label={`${id} schemas`}
              defaultValue={value.schemas.join(', ')}
              onBlur={(e) => onChange({ ...value, schemas: parseList(e.target.value) })}
            />
          </label>
        </>
      )}
    </div>
  );
}
