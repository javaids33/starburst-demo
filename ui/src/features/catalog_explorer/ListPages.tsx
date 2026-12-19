import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { ConfirmDialog, EmptyState, ErrorState, Modal, PageHeader, Spinner, useToast } from '../../shell/components';
import { catalogsHref, isForbidden, useCatalogs, useSchemas, useTables } from './lib';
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
  const tables = useTables(catalog, schema);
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
      {tables.isLoading && <Spinner />}
      {tables.error && <ErrorState error={tables.error} onRetry={() => tables.refetch()} />}
      {tables.data && tables.data.length === 0 && <EmptyState title="No tables" />}
      <ul className="ce-list">
        {(tables.data ?? []).map((t) => (
          <li key={t.name}>
            <Link to={catalogsHref(catalog, schema, t.name)}>{t.name}</Link>
            <span className="sk-muted">{t.type}</span>
          </li>
        ))}
      </ul>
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
