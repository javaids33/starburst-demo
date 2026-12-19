import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import { ConfirmDialog, DataTable, Drawer, KeyValueList, errorMessage, pushToast, type Column } from '../../shell/components';
import { useProduct, useProductHealth, useProducts, type ProductSummary } from './api';
import { QState, ScoreBadge } from './ui';

function Detail({ id, healthOn, onClose }: { id: number; healthOn: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const product = useProduct(id);
  const health = useProductHealth(id, healthOn);
  const [members, setMembers] = useState<string | null>(null);
  const p = product.data;
  const text = members ?? (p?.members ?? []).join('\n');
  const save = useMutation({
    mutationFn: () =>
      api.put(`/usage/products/${id}`, {
        name: p?.name,
        description: p?.description,
        owner: p?.owner,
        tag: p?.tag,
        members: text.split(/[\s,]+/).map((m) => m.trim().toLowerCase()).filter(Boolean),
      }),
    onSuccess: () => {
      pushToast('Product saved', 'success');
      void qc.invalidateQueries({ queryKey: ['reliability'] });
      onClose();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const w = health.data?.worst;
  return (
    <QState q={product} empty="Not found" isEmpty={!p}>
      <KeyValueList
        items={[
          { label: 'Owner', value: p?.owner ?? '-' },
          { label: 'Health score', value: healthOn ? <ScoreBadge score={health.data?.score} /> : 'n/a' },
          { label: 'Worst member', value: w ? `${w.fqn} (${Math.round(w.score)})` : '-' },
        ]}
      />
      {healthOn && Array.isArray(health.data?.members) && (
        <ul data-testid="product-breakdown">
          {health.data.members.map((m) => (
            <li key={m.fqn}>
              {m.fqn}: {Math.round(m.score)}
            </li>
          ))}
        </ul>
      )}
      <label>
        Members (one table per line)
        <textarea className="sk-input" aria-label="Members" rows={8} style={{ width: '100%' }} value={text} onChange={(e) => setMembers(e.target.value)} />
      </label>
      <button className="sk-btn" disabled={save.isPending} onClick={() => save.mutate()}>
        Save members
      </button>
    </QState>
  );
}

export function Products({ healthOn }: { healthOn: boolean }) {
  const qc = useQueryClient();
  const list = useProducts();
  const [sel, setSel] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [owner, setOwner] = useState('');
  const [del, setDel] = useState<ProductSummary | null>(null);
  const done = () => void qc.invalidateQueries({ queryKey: ['reliability'] });
  const create = useMutation({
    mutationFn: () => api.post('/usage/products', { name: name.trim(), owner: owner || null, members: [] }),
    onSuccess: () => {
      setCreating(false);
      setName('');
      done();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const remove = useMutation({
    mutationFn: (p: ProductSummary) => api.del(`/usage/products/${p.id}`),
    onSuccess: () => {
      setDel(null);
      done();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const rows = (list.data?.items ?? []) as (ProductSummary & Record<string, unknown>)[];
  const cols: Column<ProductSummary & Record<string, unknown>>[] = [
    { key: 'name', label: 'Product', width: 220 },
    { key: 'owner', label: 'Owner', width: 140 },
    { key: 'member_count', label: 'Members', type: 'number', width: 90 },
    {
      key: 'x',
      label: '',
      width: 90,
      render: (_v, r) => (
        <button className="sk-btn" onClick={(e) => { e.stopPropagation(); setDel(r); }}>
          Delete
        </button>
      ),
    },
  ];
  return (
    <div>
      <div className="sk-row" style={{ marginBottom: 8 }}>
        <button className="sk-btn" onClick={() => setCreating(true)}>
          New product
        </button>
      </div>
      <QState q={list} empty="No data products" isEmpty={!rows.length}>
        <DataTable columns={cols} rows={rows} height={320} csvName="products" onRowClick={(r) => setSel(r.id)} />
      </QState>
      <Drawer open={sel != null} onClose={() => setSel(null)} title="Data product" width={520}>
        {sel != null && <Detail key={sel} id={sel} healthOn={healthOn} onClose={() => setSel(null)} />}
      </Drawer>
      <Drawer
        open={creating}
        onClose={() => setCreating(false)}
        title="New data product"
        footer={
          <button className="sk-btn" disabled={!name.trim() || create.isPending} onClick={() => create.mutate()}>
            Create
          </button>
        }
      >
        <label>
          Name <input className="sk-input" aria-label="Product name" value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          Owner <input className="sk-input" value={owner} onChange={(e) => setOwner(e.target.value)} />
        </label>
      </Drawer>
      <ConfirmDialog open={del != null} title="Delete product" body={del?.name} confirmText="Delete" danger onConfirm={() => del && remove.mutate(del)} onCancel={() => setDel(null)} />
    </div>
  );
}
