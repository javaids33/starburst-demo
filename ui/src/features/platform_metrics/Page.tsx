import { useQuery } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { api, useFeatureInstalled } from '../../shell/api';
import { EmptyState, PageHeader, Tabs } from '../../shell/components';
import './platform_metrics.css';
import CapacityTab from './CapacityTab';
import CrossTab from './CrossTab';
import GovTab from './GovTab';
import { WINDOWS } from './model';
import QueryTab from './QueryTab';
import type { Status } from './types';

export default function Page() {
  const installed = useFeatureInstalled('platform_metrics');
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') ?? 'query';
  const days = Number(params.get('days') ?? 7) || 7;
  const set = (k: string, v: string) =>
    setParams((prev) => {
      const n = new URLSearchParams(prev);
      n.set(k, v);
      return n;
    });
  const status = useQuery({ queryKey: ['platform_metrics', 'status'], queryFn: () => api.get<Status>('/platform_metrics/status'), enabled: installed });
  if (!installed) {
    return (
      <div>
        <PageHeader title="Platform metrics" />
        <EmptyState title="Platform metrics is not available" description="The platform_metrics API feature did not load." />
      </div>
    );
  }
  const cap = status.data?.capacity;
  return (
    <div className="pm-page">
      <PageHeader
        title="Platform metrics"
        subtitle="One operations view of the query plane, cluster capacity, governance and the places they meet"
        actions={
          <label className="pm-window">
            Window{' '}
            <select value={String(days)} onChange={(e) => set('days', e.target.value)} aria-label="time window">
              {WINDOWS.map((w) => (
                <option key={w.days} value={w.days}>{w.label}</option>
              ))}
            </select>
          </label>
        }
      />
      {cap && cap.seeded_hours > 0 && (
        <div className="pm-banner" role="status">
          Capacity history includes {cap.seeded_hours} hours of <strong>seeded history</strong> (simulated, not live) next to {cap.live_hours} live hours. Charts that use it say so and draw seeded points dashed.
        </div>
      )}
      <Tabs
        value={tab}
        onChange={(t) => set('tab', t)}
        tabs={[
          { id: 'query', label: 'Query plane', content: <QueryTab days={days} /> },
          { id: 'capacity', label: 'Capacity plane', content: <CapacityTab days={days} /> },
          { id: 'governance', label: 'Governance and platform', content: <GovTab days={days} /> },
          { id: 'cross', label: 'Cross-plane', content: <CrossTab days={days} /> },
        ]}
      />
    </div>
  );
}
