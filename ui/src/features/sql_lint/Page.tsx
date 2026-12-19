import { useState } from 'react';
import { EmptyState, ErrorState, PageHeader } from '../../shell/components';
import ReadsWrites from './ReadsWrites';
import { checkSql, splitStatements, type CheckResult } from './lib';

/** Standalone validator: paste SQL, see Trino errors, warnings and the reads and writes per statement. */
export default function Page() {
  const [sql, setSql] = useState('');
  const [catalog, setCatalog] = useState('');
  const [schema, setSchema] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [error, setError] = useState<unknown>(null);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      const stmts = splitStatements(sql).map((s) => s.text);
      setResult(await checkSql(stmts, catalog || undefined, schema || undefined));
    } catch (e) {
      setResult(null);
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="SQL validation"
        subtitle="Checks statements with Trino EXPLAIN. Nothing is scanned or written. Use Validate in the Query editor for inline markers."
      />
      <div style={{ display: 'grid', gap: 8, maxWidth: 900 }}>
        <textarea
          aria-label="SQL statements"
          value={sql}
          onChange={(e) => setSql(e.target.value)}
          rows={10}
          spellCheck={false}
          style={{ fontFamily: 'var(--font-mono)', fontSize: 13, width: '100%' }}
        />
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input aria-label="Catalog" placeholder="catalog" value={catalog} onChange={(e) => setCatalog(e.target.value)} />
          <input aria-label="Schema" placeholder="schema" value={schema} onChange={(e) => setSchema(e.target.value)} />
          <button type="button" onClick={run} disabled={busy || !sql.trim()}>
            {busy ? 'Checking...' : 'Validate'}
          </button>
        </div>
        {error !== null && <ErrorState error={error} onRetry={run} />}
        {result &&
          (result.diagnostics.length > 0 ? (
            <ul aria-label="Diagnostics" style={{ margin: 0, paddingLeft: 16 }}>
              {result.diagnostics.map((d, i) => (
                <li key={i} style={{ color: d.severity === 'error' ? 'var(--danger)' : 'var(--warn)' }}>
                  Statement {d.idx + 1}, line {d.line}, column {d.col}: {d.message}
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState title="No problems found" description="Every statement passed validation." />
          ))}
        {result && <ReadsWrites io={result.io} diagnostics={result.diagnostics} />}
      </div>
    </div>
  );
}
