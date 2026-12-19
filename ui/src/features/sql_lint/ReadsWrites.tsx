import type { CSSProperties } from 'react';
import type { Diagnostic, IoEntry } from './lib';

const cell: CSSProperties = { padding: '4px 8px', borderBottom: '1px solid var(--border)', textAlign: 'left', verticalAlign: 'top' };
const mono: CSSProperties = { fontFamily: 'var(--font-mono)', fontSize: 12 };

/** Results panel: reads and writes per statement, with the number of diagnostics. */
export default function ReadsWrites({ io, diagnostics }: { io: IoEntry[]; diagnostics: Diagnostic[] }) {
  const errors = diagnostics.filter((d) => d.severity === 'error').length;
  const warnings = diagnostics.filter((d) => d.severity !== 'error').length;
  return (
    <div data-testid="sql-lint-io" style={{ padding: 8 }}>
      <div style={{ marginBottom: 8, color: 'var(--text-muted)' }}>
        {errors} error(s), {warnings} warning(s). Nothing was scanned or written.
      </div>
      {io.length === 0 ? (
        <div style={{ color: 'var(--text-muted)' }}>No statements to check.</div>
      ) : (
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead>
            <tr>
              <th style={cell}>#</th>
              <th style={cell}>Reads</th>
              <th style={cell}>Writes</th>
            </tr>
          </thead>
          <tbody>
            {io.map((e) => (
              <tr key={e.idx}>
                <td style={cell}>{e.idx + 1}</td>
                <td style={{ ...cell, ...mono }}>{e.reads.length ? e.reads.join(', ') : '-'}</td>
                <td style={{ ...cell, ...mono }}>{e.writes ?? '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
