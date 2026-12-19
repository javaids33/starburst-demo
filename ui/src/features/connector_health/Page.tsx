import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, ErrorState, PageHeader, Spinner, Tabs } from '../../shell/components';
import { CatalogCard } from './CatalogCard';
import { DirectPane } from './DirectPane';
import { BASE_KEY } from './keys';
import { type CatalogList, DEFAULT_WINDOW, WINDOWS, sortCatalogs } from './model';

const LIST_MS = 30_000;

function HealthPane() {
  const [minutes, setMinutes] = useState<number>(DEFAULT_WINDOW);
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: [...BASE_KEY, 'catalogs', minutes],
    queryFn: () => api.get<CatalogList>('/connector_health/catalogs', { minutes }),
    refetchInterval: LIST_MS,
  });
  return (
    <>
      <div className="ch-health-bar">
        <label className="ch-window">
          window
          <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} aria-label="window">
            {WINDOWS.map((m) => (
              <option key={m} value={m}>
                {m >= 60 ? `${m / 60} h` : `${m} min`}
              </option>
            ))}
          </select>
        </label>
      </div>
      {list.isLoading && <Spinner label="Loading connectors" />}
      {list.error && <ErrorState error={list.error} onRetry={() => void qc.invalidateQueries({ queryKey: BASE_KEY })} />}
      {list.data && list.data.items.length === 0 && (
        <EmptyState
          title="No catalogs yet"
          description="The health worker lists catalogs every 30 seconds. system and jmx are never probed."
        />
      )}
      {list.data && list.data.items.length > 0 && (
        <div className="ch-grid">
          {sortCatalogs(list.data.items).map((item) => (
            <CatalogCard key={item.catalog} item={item} minutes={minutes} />
          ))}
        </div>
      )}
    </>
  );
}

export default function Page() {
  const [tab, setTab] = useState('health');
  return (
    <div className="ch-page">
      <PageHeader
        title="Connectors"
        subtitle="Per-catalog probes every 30s and external error rate from query_events. Direct connections shows how hard JDBC catalogs lean on their source databases."
      />
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { id: 'health', label: 'Health', content: <HealthPane /> },
          { id: 'direct', label: 'Direct connections', content: <DirectPane /> },
        ]}
      />
    </div>
  );
}
