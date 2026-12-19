import { useState } from 'react';
import { EmptyState, ErrorState, PageHeader, Spinner, fmtNumber } from '../../shell/components';
import { people, useJoinSuggestions } from './api';
import InsightsPanel from './InsightsPanel';
import './usage_insights.css';

function JoinFinder() {
  const [left, setLeft] = useState('');
  const [right, setRight] = useState('');
  const l = left.trim().toLowerCase();
  const r = right.trim().toLowerCase();
  const q = useJoinSuggestions(l, r);
  return (
    <section data-testid="join-finder">
      <h4>How do people join these two tables?</h4>
      <div className="sk-ui-finder">
        <input aria-label="Left table" placeholder="catalog.schema.table" value={left} onChange={(e) => setLeft(e.target.value)} />
        <span className="sk-muted">with</span>
        <input aria-label="Right table" placeholder="catalog.schema.table" value={right} onChange={(e) => setRight(e.target.value)} />
      </div>
      {q.isFetching && <Spinner label="Looking" />}
      {q.error && <ErrorState error={q.error} />}
      {q.data && q.data.items.length === 0 && (
        <EmptyState title="No shared join pattern" description={`No join between these tables has been used by ${q.data.k} or more people you can see.`} />
      )}
      {q.data?.items.map((c) => (
        <div key={c.condition} className="sk-ui-cond">
          <code>
            {l.split('.').pop()}.{c.left_column} = {r.split('.').pop()}.{c.right_column}
          </code>
          <span className="sk-ui-who">{people(c.users)}</span>
          <span className="sk-muted">{fmtNumber(c.queries)} queries</span>
        </div>
      ))}
    </section>
  );
}

export default function Page() {
  const [fqn, setFqn] = useState('');
  const [active, setActive] = useState('');
  return (
    <div className="sk-stack sk-ui">
      <PageHeader
        title="Usage insights"
        subtitle="How other people use a table: common joins, filters, columns and tools. Only patterns you are allowed to see, used by several people."
      />
      <JoinFinder />
      <section>
        <h4>Insights for a table</h4>
        <form
          className="sk-ui-finder"
          onSubmit={(e) => {
            e.preventDefault();
            setActive(fqn.trim().toLowerCase());
          }}
        >
          <input aria-label="Table" placeholder="catalog.schema.table" value={fqn} onChange={(e) => setFqn(e.target.value)} />
          <button type="submit" className="sk-btn">
            Show insights
          </button>
        </form>
        {active.split('.').length === 3 && <InsightsPanel fqn={active} />}
      </section>
    </div>
  );
}
