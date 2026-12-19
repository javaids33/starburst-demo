import { useState } from 'react';
import { Route, Routes, useParams } from 'react-router-dom';
import { EmptyState } from '../../shell/components';
import { Tree } from './Tree';
import { CatalogPage, SchemaPage } from './ListPages';
import { TablePage } from './TablePage';
import { AdminCtx } from './admin';
import './explorer.css';

function Welcome() {
  return <EmptyState title="Catalog explorer" description="Pick a catalog, schema or table from the tree." />;
}

export default function Page() {
  const params = useParams();
  const [c, s, t] = (params['*'] ?? '').split('/').filter(Boolean).map(decodeURIComponent);
  const [admin, setAdmin] = useState(true);
  return (
    <AdminCtx.Provider value={{ admin, forbid: () => setAdmin(false) }}>
      <div className="ce-layout">
        <Tree sel={{ catalog: c, schema: s, table: t }} />
        <main className="ce-main">
          {t ? (
            <TablePage key={`${c}.${s}.${t}`} catalog={c} schema={s} table={t} />
          ) : s ? (
            <SchemaPage catalog={c} schema={s} />
          ) : c ? (
            <CatalogPage catalog={c} />
          ) : (
            <Routes>
              <Route path="*" element={<Welcome />} />
            </Routes>
          )}
        </main>
      </div>
    </AdminCtx.Provider>
  );
}
