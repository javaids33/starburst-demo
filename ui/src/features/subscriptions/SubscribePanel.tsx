import { useState } from 'react';
import type { TableCtx } from '../../shell/extensions';
import { describeSub, fqnOf, KINDS, type Sub } from './model';
import { useMySubs, useSubscribe, useUnsubscribe, useUpdateSub } from './queries';

type Props = Pick<TableCtx, 'catalog' | 'schema' | 'table'>;

function useCurrent(fqn: string): { sub: Sub | undefined; loading: boolean } {
  const q = useMySubs();
  return { sub: q.data?.items?.find((s) => s.subject_fqn === fqn), loading: q.isLoading };
}

/** Compact toggle shown next to the table badges. */
export function SubscribeBadge({ table }: { table: Props }) {
  const fqn = fqnOf(table);
  const { sub, loading } = useCurrent(fqn);
  const subscribe = useSubscribe();
  const unsubscribe = useUnsubscribe();
  if (loading) return null;
  return (
    <button
      type="button"
      className="sk-btn"
      aria-pressed={!!sub}
      disabled={subscribe.isPending || unsubscribe.isPending}
      onClick={() => (sub ? unsubscribe.mutate(sub.id) : subscribe.mutate({ subject_fqn: fqn }))}
    >
      {sub ? 'Subscribed' : 'Subscribe'}
    </button>
  );
}

/** Sidebar panel on the table page: subscribe plus options. */
export function SubscribePanel(props: Record<string, unknown>) {
  const t = props as unknown as Props;
  const fqn = fqnOf(t);
  const { sub } = useCurrent(fqn);
  const subscribe = useSubscribe();
  const update = useUpdateSub();
  const unsubscribe = useUnsubscribe();
  const [kindsOpen, setKindsOpen] = useState(false);

  return (
    <section aria-label="Failure subscription" style={{ padding: 8, borderBottom: '1px solid var(--border)' }}>
      <h4 style={{ margin: '0 0 6px' }}>Failure alerts</h4>
      {!sub ? (
        <>
          <p style={{ color: 'var(--text-muted)', margin: '0 0 6px' }}>
            Get notified when this table, or anything upstream of it, fails.
          </p>
          <button type="button" className="sk-btn" onClick={() => subscribe.mutate({ subject_fqn: fqn })}>
            Subscribe
          </button>
        </>
      ) : (
        <>
          <p style={{ color: 'var(--text-muted)', margin: '0 0 6px' }}>{describeSub(sub)}</p>
          <label style={{ display: 'block' }}>
            <input
              type="checkbox"
              checked={sub.include_upstream}
              onChange={(e) => update.mutate({ id: sub.id, include_upstream: e.target.checked })}
            />{' '}
            Include upstream failures
          </label>
          <label style={{ display: 'block', margin: '6px 0' }}>
            Min severity{' '}
            <select
              value={sub.min_severity}
              onChange={(e) => update.mutate({ id: sub.id, min_severity: e.target.value as Sub['min_severity'] })}
            >
              <option value="info">info</option>
              <option value="warning">warning</option>
              <option value="critical">critical</option>
            </select>
          </label>
          <button type="button" className="sk-btn" onClick={() => setKindsOpen((v) => !v)}>
            Kinds ({sub.kinds.length || 'all'})
          </button>
          {kindsOpen && (
            <div style={{ margin: '6px 0' }}>
              {KINDS.map((k) => (
                <label key={k} style={{ display: 'block' }}>
                  <input
                    type="checkbox"
                    checked={sub.kinds.includes(k)}
                    onChange={(e) =>
                      update.mutate({
                        id: sub.id,
                        kinds: e.target.checked ? [...sub.kinds, k] : sub.kinds.filter((x) => x !== k),
                      })
                    }
                  />{' '}
                  {k}
                </label>
              ))}
              <small style={{ color: 'var(--text-muted)' }}>None selected means all kinds.</small>
            </div>
          )}
          <div style={{ marginTop: 6 }}>
            <button type="button" className="sk-btn" onClick={() => unsubscribe.mutate(sub.id)}>
              Unsubscribe
            </button>
          </div>
        </>
      )}
    </section>
  );
}
