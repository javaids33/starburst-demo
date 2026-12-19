import { Route, Routes, useParams, useSearchParams } from 'react-router-dom';
import { useFeatureInstalled } from '../../shell/api';
import { EmptyState, PageHeader, Tabs, type TabDef } from '../../shell/components';
import { Checks } from './Checks';
import { Focus } from './Focus';
import { Overview, type Avail } from './Overview';
import { Products } from './Products';
import { Slas } from './Slas';
import { TablePage } from './TablePage';

function useAvail(): Avail {
  return {
    health: useFeatureInstalled('health_score'),
    sla: useFeatureInstalled('freshness_sla'),
    checks: useFeatureInstalled('quality_checks'),
    usage: useFeatureInstalled('usage'),
    incidents: useFeatureInstalled('incidents'),
    impact: useFeatureInstalled('impact_analysis'),
    subs: useFeatureInstalled('subscriptions'),
  };
}

export function buildTabs(on: Avail, add?: string): TabDef[] {
  const tabs: TabDef[] = [{ id: 'overview', label: 'Overview', content: <Overview on={on} /> }];
  if (on.sla) tabs.push({ id: 'slas', label: 'SLAs', content: <Slas prefill={add} /> });
  if (on.checks) tabs.push({ id: 'checks', label: 'Checks', content: <Checks prefill={add} /> });
  if (on.usage) tabs.push({ id: 'focus', label: 'Usage focus', content: <Focus slaOn={on.sla} checksOn={on.checks} /> });
  if (on.usage) tabs.push({ id: 'products', label: 'Data products', content: <Products healthOn={on.health} /> });
  return tabs;
}

function Home({ on }: { on: Avail }) {
  const [sp] = useSearchParams();
  const add = sp.get('add') ?? undefined;
  const tabs = buildTabs(on, add);
  if (!on.health && !on.sla && !on.checks && !on.usage) {
    return <EmptyState title="Reliability features are not installed" />;
  }
  return (
    <div>
      <PageHeader title="Reliability" subtitle="SLAs, quality checks, usage-ranked focus and health" />
      <Tabs tabs={tabs} urlParam="tab" />
    </div>
  );
}

function TableRoute({ on }: { on: Avail }) {
  const p = useParams();
  const fqn = decodeURIComponent((p['*'] ?? '').replace(/^table\//, ''));
  return <TablePage key={fqn} fqn={fqn} on={on} />;
}

export default function Page() {
  const on = useAvail();
  return (
    <Routes>
      <Route path="table/*" element={<TableRoute on={on} />} />
      <Route path="*" element={<Home on={on} />} />
    </Routes>
  );
}
