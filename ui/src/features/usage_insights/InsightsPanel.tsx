import { EmptyState, ErrorState, RelativeTime, Spinner, StatTile, fmtNumber } from '../../shell/components';
import { people, useInsights, type Insights, type JoinCondition } from './api';
import './usage_insights.css';

function Who({ users, names }: { users: number; names: string[] }) {
  return (
    <span className="sk-ui-who" title={names.length ? names.join(', ') : undefined}>
      {people(users)}
      {names.length > 0 && <span className="sk-muted"> ({names.length > 3 ? `${names.slice(0, 3).join(', ')}, ...` : names.join(', ')})</span>}
    </span>
  );
}

function Cond({ c }: { c: JoinCondition }) {
  return (
    <div className="sk-ui-cond">
      <code data-testid="join-condition">{c.condition}</code>
      <Who users={c.users} names={c.team_users} />
      <span className="sk-muted">{fmtNumber(c.queries)} queries</span>
    </div>
  );
}

export function InsightsBody({ ins }: { ins: Insights }) {
  if (ins.restricted) {
    return (
      <EmptyState
        title="Usage insights are not available for this table"
        description="Insights are built only from queries whose every input table you are allowed to read, and you have no access to this table."
      />
    );
  }
  const none = !ins.partners.length && !ins.filters.length && !ins.columns.length && !ins.shapes.length && !ins.tools.length;
  return (
    <div className="sk-stack sk-ui" data-testid="insights-panel">
      <div className="sk-tiles">
        <StatTile label={`Queries (${ins.window_days}d)`} value={ins.summary.queries == null ? '-' : fmtNumber(ins.summary.queries)} />
        <StatTile label="People" value={ins.summary.users == null ? '-' : fmtNumber(ins.summary.users)} />
        <StatTile label="Privacy threshold" value={`${ins.k}+ people`} />
      </div>
      <div className="sk-muted sk-ui-note" data-testid="insights-scope">
        {ins.scope.admin ? 'Admin view: every query is considered. ' : `Built from ${ins.scope.rule}. `}
        Patterns used by fewer than {ins.k} people are hidden{ins.scope.admin ? '' : '; other users are not named outside your team'}.
      </div>
      {none && (
        <EmptyState title="No shared patterns yet" description={`Nothing here has been used by ${ins.k} or more people in the last ${ins.window_days} days.`} />
      )}
      {ins.partners.length > 0 && (
        <section>
          <h4>Commonly joined with</h4>
          {ins.partners.map((p) => (
            <div key={p.partner} className="sk-ui-partner" data-testid="join-partner">
              <div className="sk-ui-partner-head">
                <strong>{p.partner}</strong>
                <Who users={p.users} names={p.team_users} />
                <span className="sk-muted">
                  {fmtNumber(p.queries)} queries{p.last_seen ? <>, last <RelativeTime value={p.last_seen} /></> : null}
                </span>
              </div>
              {p.conditions.map((c) => (
                <Cond key={c.condition} c={c} />
              ))}
            </div>
          ))}
        </section>
      )}
      {ins.filters.length > 0 && (
        <section>
          <h4>Common filters</h4>
          {ins.filters.map((f) => (
            <div key={f.predicate} className="sk-ui-cond" data-testid="filter-pattern">
              <code>{f.predicate}</code>
              <Who users={f.users} names={f.team_users} />
              <span className="sk-muted">{fmtNumber(f.queries)} queries</span>
            </div>
          ))}
        </section>
      )}
      <div className="sk-row-2">
        {ins.columns.length > 0 && (
          <section>
            <h4>Popular columns</h4>
            {ins.columns.map((c) => (
              <div key={c.column} className="sk-ui-cond" data-testid="popular-column">
                <code>{c.column}</code>
                <span className="sk-muted">{people(c.users)}</span>
                <span className="sk-muted">{fmtNumber(c.queries)} queries</span>
              </div>
            ))}
          </section>
        )}
        {ins.tools.length > 0 && (
          <section>
            <h4>Top tools</h4>
            {ins.tools.map((t) => (
              <div key={t.tool} className="sk-ui-cond" data-testid="tool-use">
                <code>{t.tool}</code>
                <span className="sk-muted">{people(t.users)}</span>
                <span className="sk-muted">{fmtNumber(t.queries)} queries</span>
              </div>
            ))}
          </section>
        )}
      </div>
      {ins.shapes.length > 0 && (
        <section>
          <h4>Typical queries</h4>
          {ins.shapes.map((s) => (
            <div key={s.fingerprint} className="sk-ui-shape" data-testid="query-shape">
              <div className="sk-ui-partner-head">
                <Who users={s.users} names={[]} />
                <span className="sk-muted">{fmtNumber(s.queries)} runs</span>
              </div>
              <pre>{s.example}</pre>
              {s.example_raw && (
                <details>
                  <summary>Original SQL from {s.example_user}</summary>
                  <pre>{s.example_raw}</pre>
                </details>
              )}
            </div>
          ))}
          <div className="sk-muted sk-ui-note">Literals are masked as ?.</div>
        </section>
      )}
    </div>
  );
}

/** "How others use this table" tab on the catalog table page. */
export default function InsightsPanel({ fqn }: { fqn: string }) {
  const q = useInsights(fqn);
  if (q.isLoading) return <Spinner label="Mining usage" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return null;
  return <InsightsBody ins={q.data} />;
}
