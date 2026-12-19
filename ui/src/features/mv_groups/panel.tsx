import { Link } from 'react-router-dom';
import { useGroupsForMv, useStatus, type Group } from './api';
import { StatusTree } from './StatusTree';

function GroupBlock({ group, mvFqn }: { group: Group; mvFqn?: string }) {
  const st = useStatus(group.id);
  return (
    <div data-testid={`mvg-group-${group.name}`} style={{ marginBottom: 12 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
        <strong>{group.name}</strong>
        <span className="sk-muted">target {group.target_fqn}</span>
        <Link to="/workflows/mv-groups">Open</Link>
      </div>
      {st.data && <StatusTree nodes={st.data.nodes} highlight={mvFqn} />}
      {st.data?.hold_reason && (
        <p className="sk-badge" data-tone="warn" role="status">
          {st.data.hold_reason}
        </p>
      )}
    </div>
  );
}

/** mv.detail panel: the refresh groups this MV takes part in, with the upstream tree and any hold reason. */
export function MvGroupPanel(props: Record<string, unknown>) {
  const raw = props.mvId ?? props.mv_id;
  const id = typeof raw === 'number' ? raw : Number(raw);
  const q = useGroupsForMv(Number.isFinite(id) ? id : 0);
  const groups = q.data?.items ?? [];
  if (groups.length === 0) return null;
  const fqn = typeof props.mvFqn === 'string' ? props.mvFqn : undefined;
  return (
    <section className="sk-card" data-testid="mvg-panel">
      <h3>Refresh groups</h3>
      {groups.map((g) => (
        <GroupBlock key={g.id} group={g} mvFqn={fqn} />
      ))}
    </section>
  );
}
