import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { ConfirmDialog, EmptyState, ErrorState, Modal, PageHeader, RelativeTime, Spinner, useToast } from '../../shell/components';
import { TagChips } from './Chips';
import { catalogsHref, isForbidden, useCatalogs, useObjects, useSchemas, type ObjectRow } from './lib';
import { useAdmin } from './admin';

export function CatalogPage({ catalog }: { catalog: string }) {
  const schemas = useSchemas(catalog);
  const cats = useCatalogs();
  const connector = cats.data?.find((c) => c.name === catalog)?.connector;
  const { admin, forbid } = useAdmin();
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');

  const create = async () => {
    try {
      await api.post('/catalog_explorer/schemas', { catalog, schema: name, confirm: name });
      toast.success(`Created schema ${name}`);
      setOpen(false);
      setName('');
      await qc.invalidateQueries({ queryKey: ['ce', 'tree'] });
    } catch (e) {
      if (isForbidden(e)) forbid();
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <div>
      <PageHeader
        title={catalog}
        subtitle={connector ? `Catalog - connector ${connector}` : 'Catalog'}
        actions={admin && <button className="sk-btn" onClick={() => setOpen(true)}>Create schema</button>}
      />
      {schemas.isLoading && <Spinner />}
      {schemas.error && <ErrorState error={schemas.error} onRetry={() => schemas.refetch()} />}
      {schemas.data && schemas.data.length === 0 && <EmptyState title="No schemas" />}
      <ul className="ce-list">
        {(schemas.data ?? []).map((s) => (
          <li key={s}>
            <Link to={catalogsHref(catalog, s)}>{s}</Link>
          </li>
        ))}
      </ul>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Create schema"
        footer={
          <>
            <button className="sk-btn" onClick={() => setOpen(false)}>Cancel</button>
            <button className="sk-btn sk-btn-primary" disabled={!name} onClick={create}>Create</button>
          </>
        }
      >
        <label>
          Schema name
          <input className="sk-input" style={{ display: 'block', width: '100%' }} aria-label="Schema name" value={name} onChange={(e) => setName(e.target.value)} />
        </label>
      </Modal>
    </div>
  );
}

export function SchemaPage({ catalog, schema }: { catalog: string; schema: string }) {
  const [q, setQ] = useState('');
  const [certified, setCertified] = useState(false);
  const [pii, setPii] = useState(false);
  const [tier, setTier] = useState('');
  const [heat, setHeat] = useState('');
  const [sort, setSort] = useState('name');
  const [order, setOrder] = useState<'asc' | 'desc'>('asc');
  const [offset, setOffset] = useState(0);
  const limit = 100;
  const tables = useObjects(catalog, schema, {
    q: q || undefined,
    certified: certified || undefined,
    pii: pii || undefined,
    tier: tier || undefined,
    heat: heat || undefined,
    sort,
    order,
    limit,
    offset,
  });
  const page = tables.data;
  const filtered = !!(q || certified || pii || tier || heat);
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setOffset(0);
  };
  const toggleSort = (key: string, numeric = false) => {
    if (sort === key) setOrder(order === 'asc' ? 'desc' : 'asc');
    else {
      setSort(key);
      setOrder(numeric ? 'desc' : 'asc');
    }
    setOffset(0);
  };
  const Th = ({ k, label, numeric }: { k: string; label: string; numeric?: boolean }) => (
    <th className={numeric ? 'num' : undefined} aria-sort={sort === k ? (order === 'asc' ? 'ascending' : 'descending') : 'none'}>
      <button type="button" onClick={() => toggleSort(k, numeric)} aria-label={`Sort by ${label}`}>
        {label}
        {sort === k ? (order === 'asc' ? ' \u25B2' : ' \u25BC') : ''}
      </button>
    </th>
  );
  const { admin, forbid } = useAdmin();
  const qc = useQueryClient();
  const toast = useToast();
  const navigate = useNavigate();
  const [ctas, setCtas] = useState(false);
  const [ctasName, setCtasName] = useState('');
  const [ctasSql, setCtasSql] = useState('SELECT 1 AS x');
  const [drop, setDrop] = useState(false);

  const fail = (e: unknown) => {
    if (isForbidden(e)) forbid();
    toast.error(e instanceof Error ? e.message : String(e));
  };
  const doCtas = async () => {
    try {
      await api.post('/catalog_explorer/ctas', { catalog, schema, table: ctasName, sql: ctasSql });
      toast.success(`Created table ${ctasName}`);
      setCtas(false);
      await qc.invalidateQueries({ queryKey: ['ce', 'tree'] });
    } catch (e) {
      fail(e);
    }
  };
  const doDrop = async () => {
    try {
      await api.del(`/catalog_explorer/schemas/${encodeURIComponent(catalog)}/${encodeURIComponent(schema)}`, { confirm: schema });
      toast.success(`Dropped schema ${schema}`);
      setDrop(false);
      await qc.invalidateQueries({ queryKey: ['ce', 'tree'] });
      navigate(catalogsHref(catalog));
    } catch (e) {
      setDrop(false);
      fail(e);
    }
  };
  return (
    <div>
      <PageHeader
        title={`${catalog}.${schema}`}
        subtitle="Schema"
        actions={
          admin && (
            <>
              <button className="sk-btn" onClick={() => setCtas(true)}>Create table from SELECT</button>
              <button className="sk-btn sk-btn-danger" onClick={() => setDrop(true)}>Drop schema</button>
            </>
          )
        }
      />
      <div className="ce-filters">
        <input className="sk-input" placeholder="Filter by name, owner, domain..." aria-label="Filter objects" value={q} onChange={(e) => reset(setQ)(e.target.value)} />
        <label><input type="checkbox" checked={certified} onChange={(e) => reset(setCertified)(e.target.checked)} /> Certified{page ? ` (${page.facets.certified})` : ''}</label>
        <label><input type="checkbox" checked={pii} onChange={(e) => reset(setPii)(e.target.checked)} /> PII{page ? ` (${page.facets.pii})` : ''}</label>
        <select className="sk-input" aria-label="Tier" value={tier} onChange={(e) => reset(setTier)(e.target.value)}>
          <option value="">Any tier</option>
          {Object.entries(page?.facets.tiers ?? {}).map(([t, n]) => <option key={t} value={t}>{`${t} (${n})`}</option>)}
        </select>
        <select className="sk-input" aria-label="Heat" value={heat} onChange={(e) => reset(setHeat)(e.target.value)}>
          <option value="">Any heat</option>
          {Object.entries(page?.facets.heat ?? {}).map(([h, n]) => <option key={h} value={h}>{`${h} (${n})`}</option>)}
        </select>
        {page && <span className="sk-muted">{filtered ? `${page.total} of ${page.all}` : `${page.all}`} objects</span>}
      </div>
      {tables.isLoading && <Spinner />}
      {tables.error && <ErrorState error={tables.error} onRetry={() => tables.refetch()} />}
      {page && page.total === 0 && <EmptyState title={filtered ? 'No objects match the filters' : 'No tables'} />}
      {page && page.total > 0 && (
        <table className="ce-grid" aria-label="Objects">
          <thead>
            <tr>
              <Th k="name" label="Name" />
              <Th k="type" label="Type" />
              <Th k="certified" label="Tags" />
              <Th k="owner" label="Owner" />
              <Th k="last_updated" label="Updated" />
              <Th k="reads_30d" label="Reads 30d" numeric />
              <Th k="heat" label="Heat" />
              <Th k="health" label="Health" numeric />
            </tr>
          </thead>
          <tbody>
            {page.items.map((t: ObjectRow) => (
              <tr key={t.name}>
                <td><Link to={catalogsHref(catalog, schema, t.name)}>{t.name}</Link></td>
                <td className="sk-muted">{t.type}</td>
                <td><TagChips m={{ certified: t.certified, tier: t.tier, pii: t.pii, domain: t.domain }} /></td>
                <td>{t.owner ?? <span className="sk-muted">-</span>}</td>
                <td>{t.last_updated ? <RelativeTime value={t.last_updated} /> : <span className="sk-muted">-</span>}</td>
                <td className="num">{page.sources.dataset_heat ? t.reads_30d : <span className="sk-muted">-</span>}</td>
                <td>{t.heat ? <span className={`ce-chip ce-heat-${t.heat}`}>{t.heat}</span> : <span className="sk-muted">-</span>}</td>
                <td className="num" title={t.health_flags.join(', ')}>{t.health ?? <span className="sk-muted">-</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {page && page.total > limit && (
        <div className="ce-pager">
          <button className="sk-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button>
          <span className="sk-muted">{offset + 1}-{Math.min(offset + limit, page.total)} of {page.total}</span>
          <button className="sk-btn" disabled={offset + limit >= page.total} onClick={() => setOffset(offset + limit)}>Next</button>
        </div>
      )}
      <Modal
        open={ctas}
        onClose={() => setCtas(false)}
        title="Create table from SELECT"
        footer={
          <>
            <button className="sk-btn" onClick={() => setCtas(false)}>Cancel</button>
            <button className="sk-btn sk-btn-primary" disabled={!ctasName || !ctasSql.trim()} onClick={doCtas}>Create</button>
          </>
        }
      >
        <label>
          Table name
          <input className="sk-input" style={{ display: 'block', width: '100%' }} aria-label="Table name" value={ctasName} onChange={(e) => setCtasName(e.target.value)} />
        </label>
        <label style={{ display: 'block', marginTop: 8 }}>
          SELECT statement
          <textarea className="sk-input sk-mono" style={{ display: 'block', width: '100%', minHeight: 120 }} aria-label="SELECT statement" value={ctasSql} onChange={(e) => setCtasSql(e.target.value)} />
        </label>
      </Modal>
      <ConfirmDialog
        open={drop}
        danger
        title="Drop schema"
        body={`This drops schema ${catalog}.${schema}. It must be empty.`}
        confirmText="Drop schema"
        typedName={schema}
        onConfirm={doDrop}
        onCancel={() => setDrop(false)}
      />
    </div>
  );
}
