import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Spinner } from '../../shell/components';
import { TagChips } from './Chips';
import { catalogsHref, useCatalogs, useSchemas, useTablePage } from './lib';

const PAGE = 100;

interface Sel {
  catalog?: string;
  schema?: string;
  table?: string;
}

const match = (name: string, f: string) => !f || name.toLowerCase().includes(f.toLowerCase());

function Row({ label, href, depth, open, onToggle, active, title, extra }: { label: string; href: string; depth: number; open?: boolean; onToggle?: () => void; active: boolean; title?: string; extra?: React.ReactNode }) {
  return (
    <div className="ce-row" data-active={active} style={{ paddingLeft: 6 + depth * 14 }}>
      <button type="button" className="ce-caret" aria-label={open ? 'Collapse' : 'Expand'} onClick={onToggle} disabled={!onToggle}>
        {onToggle ? (open ? '\u25BE' : '\u25B8') : ''}
      </button>
      <Link to={href} title={title ?? label}>
        {label}
      </Link>
      {extra}
    </div>
  );
}

function SchemaNode({ catalog, schema, sel, filter }: { catalog: string; schema: string; sel: Sel; filter: string }) {
  const onPath = sel.catalog === catalog && sel.schema === schema;
  const [open, setOpen] = useState(onPath && !!sel.table);
  const [limit, setLimit] = useState(PAGE);
  const nameHit = match(schema, filter);
  const tableFilter = nameHit ? '' : filter;
  const tables = useTablePage(catalog, schema, limit, tableFilter, open || !!filter);
  const shown = tables.data?.tables ?? [];
  const total = tables.data?.total ?? shown.length;
  if (filter && !nameHit && tables.data && shown.length === 0) return null;
  const expanded = open || (!!filter && shown.length > 0);
  return (
    <div>
      <Row label={schema} href={catalogsHref(catalog, schema)} depth={1} open={expanded} onToggle={() => setOpen(!open)} active={onPath && !sel.table} />
      {expanded && tables.isLoading && <div style={{ paddingLeft: 36 }}><Spinner /></div>}
      {expanded &&
        shown.map((t) => (
          <Row
            key={t.name}
            label={t.name}
            title={`${t.name} (${t.type})`}
            href={catalogsHref(catalog, schema, t.name)}
            depth={2}
            active={onPath && sel.table === t.name}
            extra={<TagChips compact m={{ certified: !!t.certified, tier: t.tier ?? null, pii: !!t.pii }} />}
          />
        ))}
      {expanded && total > shown.length && (
        <button type="button" className="sk-btn sk-btn-ghost ce-more" onClick={() => setLimit(limit + PAGE)}>
          Show more ({total - shown.length} remaining)
        </button>
      )}
    </div>
  );
}

function CatalogNode({ name, connector, sel, filter }: { name: string; connector: string; sel: Sel; filter: string }) {
  const [open, setOpen] = useState(sel.catalog === name);
  const schemas = useSchemas(name, open || !!filter);
  const expanded = open || (!!filter && (schemas.data ?? []).some((s) => match(s, filter)));
  const nameHit = match(name, filter);
  return (
    <div>
      <Row label={name} title={`${name} (${connector})`} href={catalogsHref(name)} depth={0} open={expanded} onToggle={() => setOpen(!open)} active={sel.catalog === name && !sel.schema} />
      {open && schemas.isLoading && <div style={{ paddingLeft: 24 }}><Spinner /></div>}
      {(open || !!filter) &&
        (schemas.data ?? []).map((s) => <SchemaNode key={s} catalog={name} schema={s} sel={sel} filter={nameHit ? '' : filter} />)}
    </div>
  );
}

export function Tree({ sel }: { sel: Sel }) {
  const [filter, setFilter] = useState('');
  const cats = useCatalogs();
  return (
    <aside className="ce-tree" aria-label="Catalog tree">
      <input className="sk-input" style={{ width: '100%' }} placeholder="Filter..." aria-label="Filter tree" value={filter} onChange={(e) => setFilter(e.target.value)} />
      {cats.isLoading && <Spinner />}
      {cats.error && <div className="sk-muted">Failed to load catalogs</div>}
      {(cats.data ?? []).map((c) => (
        <CatalogNode key={c.name} name={c.name} connector={c.connector} sel={sel} filter={filter} />
      ))}
    </aside>
  );
}
