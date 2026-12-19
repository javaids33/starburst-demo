import type { TableCtx } from '../../shell/extensions';
import './gov_tags.css';
import { tableFqn, useEffective } from './hooks';

/** Owner and sensitivity chips shown next to a table name. Renders nothing while loading or on error. */
export function OwnerBadges({ table }: { table: TableCtx }) {
  const { data } = useEffective(tableFqn(table));
  if (!data) return null;
  const owner = data.contacts.owner;
  const sens = data.tags.sensitivity;
  if (!owner && !sens) return null;
  return (
    <span className="gt-chips">
      {owner && (
        <span className="sk-badge" title={`owner (from ${owner.inherited_from})`} data-testid="gt-owner">
          owner: {owner.value}
        </span>
      )}
      {sens && (
        <span className="sk-badge gt-sens" data-sens={sens.value} title={`from ${sens.inherited_from}`} data-testid="gt-sens">
          {sens.value}
        </span>
      )}
    </span>
  );
}
