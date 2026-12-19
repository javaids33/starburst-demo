import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError } from '../../shell/api';
import { ConfirmDialog, EmptyState, ErrorState, errorMessage, pushToast, Spinner, StatusBadge } from '../../shell/components';
import { POLICIES, rg } from './api';
import { addChild, blankNode, flatten, removeNode, statusByPath, toNodes, toPayload, treeErrors, updateNode, type Node } from './model';

const numOrNull = (v: string) => (v.trim() === '' ? null : Number(v));
const strOrNull = (v: string) => (v.trim() === '' ? null : v.trim());

export function GroupsTab() {
  const qc = useQueryClient();
  const groups = useQuery({ queryKey: ['resource_groups', 'groups'], queryFn: rg.groups });
  const status = useQuery({ queryKey: ['resource_groups', 'status'], queryFn: rg.status, refetchInterval: 5000, retry: false });
  const [nodes, setNodes] = useState<Node[]>([]);
  const [dirty, setDirty] = useState(false);
  const [forceAsk, setForceAsk] = useState<string | null>(null);

  useEffect(() => {
    if (groups.data && !dirty) setNodes(toNodes(groups.data.items));
  }, [groups.data, dirty]);

  const rows = useMemo(() => flatten(nodes), [nodes]);
  const live = useMemo(() => statusByPath(status.data?.items ?? []), [status.data]);
  const errors = useMemo(() => treeErrors(nodes), [nodes]);

  const change = (next: Node[]) => {
    setNodes(next);
    setDirty(true);
  };
  const patch = (key: string, p: Partial<Omit<Node, 'key' | 'children'>>) => change(updateNode(nodes, key, p));

  const save = useMutation({
    mutationFn: (force: boolean) => rg.putGroups(toPayload(nodes), force),
    onSuccess: (r) => {
      pushToast(`Saved: ${r.created ?? 0} created, ${r.updated ?? 0} updated, ${r.deleted ?? 0} deleted. Trino applies it on its next refresh.`, 'success');
      setDirty(false);
      setForceAsk(null);
      void qc.invalidateQueries({ queryKey: ['resource_groups'] });
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409 && e.message.includes('force=true')) setForceAsk(e.message);
      else pushToast(`Save failed: ${errorMessage(e)}`, 'error');
    },
  });

  if (groups.isLoading) return <Spinner label="Loading groups" />;
  if (groups.error) return <ErrorState error={groups.error} onRetry={() => void groups.refetch()} />;

  return (
    <div>
      {status.data && !status.data.active && (
        <p className="sk-muted" role="status">
          Trino is not reporting queries under these groups. Start the stack with the rg profile and restart Trino (see deploy/services/resource-groups.yaml).
        </p>
      )}
      <div className="sk-row" style={{ gap: 8, marginBottom: 8 }}>
        <button type="button" className="sk-btn" onClick={() => change(addChild(nodes, null, blankNode('root_group')))}>
          Add root group
        </button>
        <button type="button" className="sk-btn sk-btn-primary" disabled={!dirty || errors.length > 0 || save.isPending} onClick={() => save.mutate(false)}>
          Save changes
        </button>
        <button type="button" className="sk-btn" disabled={!dirty} onClick={() => { setDirty(false); setNodes(toNodes(groups.data?.items ?? [])); }}>
          Discard
        </button>
        {dirty && <span className="sk-muted">Unsaved changes</span>}
      </div>
      {errors.length > 0 && (
        <ul className="sk-muted" style={{ color: 'var(--danger)' }}>
          {errors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}
      {rows.length === 0 ? (
        <EmptyState title="No resource groups" description="Add a root group to start." />
      ) : (
        <table className="sk-table" style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead>
            <tr style={{ textAlign: 'left' }}>
              <th>Group</th>
              <th title="running / queued (includes subgroups)">Live</th>
              <th>Hard concurrency</th>
              <th>Max queued</th>
              <th>Soft memory</th>
              <th>Soft concurrency</th>
              <th>Policy</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map(({ node, depth, path }) => {
              const s = live[path];
              return (
                <tr key={node.key}>
                  <td style={{ paddingLeft: 8 + depth * 20 }}>
                    <input className="sk-input" aria-label={`name ${path}`} value={node.name} onChange={(e) => patch(node.key, { name: e.target.value })} />
                  </td>
                  <td>
                    {s ? (
                      <span>
                        <StatusBadge state={s.running ? 'RUNNING' : 'IDLE'} /> {s.running} / {s.queued}
                      </span>
                    ) : (
                      <span className="sk-muted">n/a</span>
                    )}
                  </td>
                  <td>
                    <input className="sk-input" type="number" min={0} style={{ width: 80 }} aria-label={`hard concurrency ${path}`} value={node.hard_concurrency_limit} onChange={(e) => patch(node.key, { hard_concurrency_limit: Number(e.target.value) })} />
                  </td>
                  <td>
                    <input className="sk-input" type="number" min={0} style={{ width: 80 }} aria-label={`max queued ${path}`} value={node.max_queued} onChange={(e) => patch(node.key, { max_queued: Number(e.target.value) })} />
                  </td>
                  <td>
                    <input className="sk-input" style={{ width: 80 }} placeholder="30%" aria-label={`soft memory ${path}`} value={node.soft_memory_limit ?? ''} onChange={(e) => patch(node.key, { soft_memory_limit: strOrNull(e.target.value) })} />
                  </td>
                  <td>
                    <input className="sk-input" type="number" min={0} style={{ width: 80 }} aria-label={`soft concurrency ${path}`} value={node.soft_concurrency_limit ?? ''} onChange={(e) => patch(node.key, { soft_concurrency_limit: numOrNull(e.target.value) })} />
                  </td>
                  <td>
                    <select className="sk-input" aria-label={`policy ${path}`} value={node.scheduling_policy ?? ''} onChange={(e) => patch(node.key, { scheduling_policy: strOrNull(e.target.value) })}>
                      <option value="">default (fair)</option>
                      {POLICIES.map((p) => (
                        <option key={p} value={p}>
                          {p}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    <button type="button" className="sk-btn" onClick={() => change(addChild(nodes, node.key, blankNode()))}>
                      + child
                    </button>{' '}
                    <button type="button" className="sk-btn" onClick={() => change(removeNode(nodes, node.key))}>
                      Delete
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <ConfirmDialog
        open={forceAsk !== null}
        title="Delete groups that still have selectors?"
        body={forceAsk ?? ''}
        confirmText="Delete anyway"
        danger
        onConfirm={() => save.mutate(true)}
        onCancel={() => setForceAsk(null)}
      />
    </div>
  );
}
