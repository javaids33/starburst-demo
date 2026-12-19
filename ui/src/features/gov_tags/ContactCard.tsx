import type { TableRef } from '../../shell/types';
import './gov_tags.css';
import { CONTACT_FIELDS, tableFqn, useEffective } from './hooks';

const LABEL: Record<string, string> = { owner: 'Owner', team: 'Team', oncall: 'On-call', support_channel: 'Support' };

/** Compact contact card for the table sidebar slot. */
export function ContactCard(props: Record<string, unknown>) {
  // table.sidebar passes {catalog, schema, table: <name>, connector}; table.tab-style callers pass {table: TableRef}
  const table = (props.table && typeof props.table === 'object' ? props.table : props) as Partial<TableRef>;
  const ok = !!(table.catalog && table.schema && table.table);
  const fqn = ok ? tableFqn(table as TableRef) : '';
  const { data } = useEffective(fqn);
  if (!ok || !data) return null;
  const shown = CONTACT_FIELDS.filter((f) => data.contacts[f]);
  if (shown.length === 0) return null;
  return (
    <div className="gt-card" data-testid="gt-contact-card">
      <div className="gt-section" style={{ margin: 0 }}>
        <h3>Contacts</h3>
        <dl className="sk-kv">
          {shown.map((f) => (
            <div key={f}>
              <dt>{LABEL[f]}</dt>
              <dd>{data.contacts[f]?.value}</dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
}
