import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useFeatureInstalled } from '../../shell/api';
import { EmptyState, PageHeader, Tabs, useUrlFilters, type FilterValue } from '../../shell/components';
import './heat.css';
import Cleanup from './Cleanup';
import Datasets, { DEFAULT_FILTERS } from './Datasets';
import Detail from './Detail';
import Overview from './Overview';

export default function Page() {
  const installed = useFeatureInstalled('dataset_heat');
  const [filters, setFilters] = useUrlFilters<FilterValue>(DEFAULT_FILTERS);
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') ?? 'overview';
  const setTab = (t: string) =>
    setParams((prev) => {
      const n = new URLSearchParams(prev);
      n.set('tab', t);
      return n;
    });
  const [open, setOpen] = useState<string | null>(null);
  if (!installed) {
    return (
      <div>
        <PageHeader title="Dataset heat" />
        <EmptyState title="Dataset heat is not available" description="The dataset_heat API feature did not load." />
      </div>
    );
  }
  return (
    <div>
      <PageHeader title="Dataset heat" subtitle="Where the traffic goes: hot, warm, cool, cold and dormant tables, views and MVs, and what is safe to clean up" />
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { id: 'overview', label: 'Overview', content: <Overview onPick={(rating, schema) => { setFilters({ ...DEFAULT_FILTERS, rating: rating ?? '', schema: schema ?? '' }); setTab('datasets'); }} onOpen={setOpen} /> },
          { id: 'datasets', label: 'Datasets', content: <Datasets filters={filters} onFilters={setFilters} onOpen={setOpen} /> },
          { id: 'cleanup', label: 'Cleanup candidates', content: <Cleanup onOpen={setOpen} /> },
        ]}
      />
      <Detail fqn={open} onClose={() => setOpen(null)} />
    </div>
  );
}
