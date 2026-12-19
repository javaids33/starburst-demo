import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ConfirmDialog, DataTable, EmptyState, ErrorState, KeyValueList, PageHeader, Spinner, StatusBadge, useToast,
  type Column,
} from '../../shell/components';
import {
  useCreateGroup, useDeleteGroup, useGroups, usePlan, useRefreshGroup, useStatus, type Group, type PlanItem,
} from './api';
import { StatusTree } from './StatusTree';

function PlanTable({ title, items }: { title: string; items: PlanItem[] }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <h4>{title}</h4>
      {items.length === 0 ? (
        <p className="sk-muted">None</p>
      ) : (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {items.map((i) => (
            <li key={i.mv}>
              {i.mv} <span className="sk-muted">{i.reason}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function GroupDetail({ group }: { group: Group }) {
  const plan = usePlan(group.id);
  const status = useStatus(group.id);
  const refresh = useRefreshGroup();
  const toast = useToast();
  const onRefresh = () =>
    refresh.mutate(group.id, {
      onSuccess: (r) => toast.success(`Refresh started (${r.plan.order.length} MVs, ${r.plan.skipped.length} fresh)`),
      onError: (e) => toast.error(`Refresh failed to start: ${(e as Error).message}`),
    });
  return (
    <div className="sk-card" data-testid="mvg-detail">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h3>{group.name}</h3>
        <button className="sk-btn" onClick={onRefresh} disabled={refresh.isPending}>
          Refresh stale
        </button>
      </div>
      <KeyValueList
        items={[
          { label: 'Target', value: group.target_fqn ?? '-' },
          { label: 'Hold until fresh', value: group.hold_until_fresh ? 'yes' : 'no' },
          { label: 'DAG', value: group.dag_name },
          {
            label: 'Last run',
            value: status.data?.run ? (
              <span style={{ display: 'inline-flex', gap: 8, alignItems: 'center' }}>
                <StatusBadge state={status.data.run.state} />
                {status.data.dag_id && (
                  <Link to={`/workflows/dags/${status.data.dag_id}/runs/${status.data.run.run_id}`}>
                    view run ({new Date(status.data.run.started_at).toLocaleString()})
                  </Link>
                )}
              </span>
            ) : status.isLoading ? '-' : (
              <span className="sk-muted">never run: use Refresh stale to start a coordinated run</span>
            ),
          },
        ]}
      />
      {status.data?.hold_reason && (
        <p className="sk-badge" data-tone="warn" role="status">
          {status.data.hold_reason}
        </p>
      )}
      <h4>Upstream chain</h4>
      {status.isLoading ? <Spinner /> : status.data && <StatusTree nodes={status.data.nodes} />}
      <h4>Plan</h4>
      {plan.isLoading && <Spinner />}
      {plan.error && <ErrorState error={plan.error} onRetry={() => void plan.refetch()} />}
      {plan.data && (
        <>
          <PlanTable title="Will refresh (in order)" items={plan.data.refresh} />
          <PlanTable title="Skipped" items={plan.data.skipped} />
        </>
      )}
    </div>
  );
}

export default function Page() {
  const groups = useGroups();
  const create = useCreateGroup();
  const del = useDeleteGroup();
  const toast = useToast();
  const [selected, setSelected] = useState<number | null>(null);
  const [name, setName] = useState('');
  const [target, setTarget] = useState('');
  const [hold, setHold] = useState(true);
  const [confirmDel, setConfirmDel] = useState<Group | null>(null);

  const columns: Column<Group>[] = [
    { key: 'name', label: 'Group' },
    { key: 'target_fqn', label: 'Target MV' },
    { key: 'hold_until_fresh', label: 'Hold', width: 70, render: (v) => (v ? 'yes' : 'no') },
    {
      key: 'id', label: '', width: 80,
      render: (_v, row) => (
        <button className="sk-btn" onClick={(e) => { e.stopPropagation(); setConfirmDel(row); }}>
          Delete
        </button>
      ),
    },
  ];
  const sel = groups.data?.items.find((g) => g.id === selected) ?? null;

  const onCreate = () =>
    create.mutate(
      { name: name.trim(), target_mv: target.trim(), hold_until_fresh: hold },
      {
        onSuccess: (g) => { toast.success(`Group ${g.name} created`); setName(''); setTarget(''); setSelected(g.id); },
        onError: (e) => toast.error(`Could not create group: ${(e as Error).message}`),
      },
    );

  return (
    <div>
      <PageHeader
        title="MV groups"
        subtitle="Refresh a materialized view together with its stale upstream MVs; the target waits for every upstream and holds when one fails"
      />
      <form
        style={{ display: 'flex', gap: 8, marginBottom: 12, flexWrap: 'wrap', alignItems: 'center' }}
        onSubmit={(e) => { e.preventDefault(); onCreate(); }}
      >
        <input aria-label="Group name" placeholder="group name" value={name} onChange={(e) => setName(e.target.value)} />
        <input aria-label="Target MV" placeholder="target MV (catalog.schema.name or id)" value={target} onChange={(e) => setTarget(e.target.value)} style={{ minWidth: 280 }} />
        <label>
          <input type="checkbox" checked={hold} onChange={(e) => setHold(e.target.checked)} /> hold until fresh
        </label>
        <button className="sk-btn" type="submit" disabled={!name.trim() || !target.trim() || create.isPending}>
          Create group
        </button>
      </form>
      {groups.isLoading && <Spinner />}
      {groups.error && <ErrorState error={groups.error} onRetry={() => void groups.refetch()} />}
      {groups.data && groups.data.items.length === 0 && (
        <EmptyState title="No MV groups" description="Create one by naming a managed MV as the target." />
      )}
      {groups.data && groups.data.items.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <DataTable
            columns={columns}
            rows={groups.data.items}
            onRowClick={(r) => setSelected(r.id)}
            height={Math.min(400, 28 * (groups.data.items.length + 1) + 29 + 4)}
          />
        </div>
      )}
      {sel && <GroupDetail group={sel} />}
      <ConfirmDialog
        open={confirmDel != null}
        title="Delete MV group"
        body={`Delete ${confirmDel?.name ?? ''}? Its generated DAG is left in place.`}
        confirmText="Delete"
        danger
        onCancel={() => setConfirmDel(null)}
        onConfirm={() => {
          if (confirmDel) del.mutate(confirmDel.id, { onError: (e) => toast.error((e as Error).message) });
          setConfirmDel(null);
          setSelected(null);
        }}
      />
    </div>
  );
}
