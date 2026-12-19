import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, Spinner, errorMessage } from '../../shell/components';
import { SecretsForm } from './SecretsForm';
import { ApplyLog } from './ApplyLog';
import { actionTone, countByAction, defaultSelection, isSelectable, missingSecretRefs, useApply, usePlan, type OnConflict, type PlanItem } from './model';

export function PlanView({ planId }: { planId: string }) {
  const plan = usePlan(planId);
  const apply = useApply(planId);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [hideNoop, setHideNoop] = useState(true);
  const [onConflict, setOnConflict] = useState<OnConflict>('skip');
  const items = plan.data?.items ?? [];

  // Re-derive the default selection whenever the server sends a fresh plan.
  useEffect(() => {
    if (plan.data) setSelected(new Set(defaultSelection(plan.data.items)));
  }, [plan.data]);

  if (plan.isLoading) return <Spinner label="Loading plan" />;
  if (plan.isError || !plan.data) return <ErrorState error={plan.error} onRetry={() => void plan.refetch()} />;

  const counts = countByAction(items);
  const missing = missingSecretRefs(items);
  const toggle = (id: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const shown = hideNoop ? items.filter((i) => i.action !== 'noop') : items;
  const chosen = items.filter((i) => selected.has(i.id) && isSelectable(i)).map((i) => i.id);

  return (
    <div className="bi-plan">
      <p className="bi-summary" aria-label="Plan summary">
        <span className="bi-mono">{plan.data.bundle_sha.slice(0, 12)}</span>
        {plan.data.source_env ? <> from <strong>{plan.data.source_env}</strong></> : null}
        {Object.entries(counts).map(([action, n]) => (
          <span key={action} className="bi-chip" data-tone={actionTone(action)}>
            {action} {n}
          </span>
        ))}
      </p>

      {missing.length > 0 && <SecretsForm planId={planId} refs={missing} />}

      {items.length > 0 && (
        <label className="bi-field-inline">
          <input type="checkbox" checked={hideNoop} onChange={(e) => setHideNoop(e.target.checked)} />
          Hide unchanged (noop) rows
        </label>
      )}

      {items.length === 0 ? (
        <EmptyState title="Empty plan" description="The bundle contains no items." />
      ) : (
        <div className="bi-table-wrap">
          <table className="bi-table">
            <thead>
              <tr>
                <th scope="col" aria-label="Select" />
                <th scope="col">Provider</th>
                <th scope="col">Object</th>
                <th scope="col">Action</th>
                <th scope="col">SQL</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((item) => (
                <PlanRow key={item.id} item={item} checked={selected.has(item.id)} onToggle={() => toggle(item.id)} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="bi-row bi-apply">
        <label className="bi-field-inline">
          On conflict
          <select aria-label="On conflict" value={onConflict} onChange={(e) => setOnConflict(e.target.value as OnConflict)}>
            <option value="skip">skip</option>
            <option value="fail">fail</option>
          </select>
        </label>
        <button
          type="button"
          className="sk-btn"
          disabled={chosen.length === 0 || apply.isPending}
          onClick={() => apply.mutate({ item_ids: chosen, on_conflict: onConflict })}
        >
          Apply {chosen.length} item{chosen.length === 1 ? '' : 's'}
        </button>
      </div>
      {apply.isError && (
        <p className="bi-error" role="alert">
          {errorMessage(apply.error)}
        </p>
      )}

      <ApplyLog planId={planId} items={items} />
    </div>
  );
}

function PlanRow({ item, checked, onToggle }: { item: PlanItem; checked: boolean; onToggle: () => void }) {
  const label = item.fqn || item.id;
  return (
    <tr data-action={item.action}>
      <td>
        <input
          type="checkbox"
          aria-label={`select ${label}`}
          checked={checked && isSelectable(item)}
          disabled={!isSelectable(item)}
          onChange={onToggle}
        />
      </td>
      <td className="bi-mono">{item.provider}</td>
      <td className="bi-mono">
        {label}
        {item.kind && <span className="bi-hint"> {item.kind}</span>}
      </td>
      <td>
        <span className="bi-chip" data-tone={actionTone(item.action)}>
          {item.action}
        </span>
        {item.reason && <div className="bi-hint">{item.reason}</div>}
      </td>
      <td>
        {item.sql ? (
          <details>
            <summary>Show SQL</summary>
            <pre className="bi-sql">{item.sql}</pre>
          </details>
        ) : (
          <span className="bi-hint">none</span>
        )}
      </td>
    </tr>
  );
}
