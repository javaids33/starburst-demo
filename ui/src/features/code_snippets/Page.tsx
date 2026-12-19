import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { PageHeader } from '../../shell/components/basic';
import { SnippetsBody } from './CodeSnippets';

/** Hidden page query/snippets?sql=&catalog=&schema= : the same generators, full page. */
export default function CodeSnippetsPage() {
  const [params] = useSearchParams();
  const [sql, setSql] = useState(() => params.get('sql') ?? '');
  const catalog = params.get('catalog') ?? '';
  const schema = params.get('schema') ?? '';
  return (
    <div className="sk-snippet-page">
      <PageHeader title="Code snippets" subtitle="Copy the query into Python, JDBC, dbt, curl or a Starkey sidecar." />
      <label className="sk-muted" htmlFor="snippet-sql">
        SQL
      </label>
      <textarea id="snippet-sql" value={sql} onChange={(e) => setSql(e.target.value)} spellCheck={false} />
      <div style={{ height: 12 }} />
      <SnippetsBody sql={sql} catalog={catalog} schema={schema} />
    </div>
  );
}
