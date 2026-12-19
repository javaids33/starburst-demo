import { useState } from 'react';
import { useFeatureInstalled } from '../../shell/api';
import { PageHeader, Tabs, type TabDef } from '../../shell/components';
import { useJobs } from './api';
import DriftTab from './DriftTab';
import JobsTab from './JobsTab';
import ReconcileTab from './ReconcileTab';
import RunsTab from './RunsTab';
import SourcesTab from './SourcesTab';

export default function Page() {
  const drift = useFeatureInstalled('repl_schema_drift');
  const reconcile = useFeatureInstalled('repl_reconcile');
  const jobs = useJobs();
  const [jobId, setJobId] = useState<number | null>(null);
  const [tab, setTab] = useState('jobs');
  const list = jobs.data ?? [];

  const tabs: TabDef[] = [
    { id: 'sources', label: 'Sources', content: <SourcesTab /> },
    { id: 'jobs', label: 'Jobs', content: <JobsTab onOpenRuns={(id) => { setJobId(id); setTab('runs'); }} /> },
    { id: 'runs', label: 'Runs', content: <RunsTab jobs={list} jobId={jobId} onJob={setJobId} /> },
  ];
  if (drift) tabs.push({ id: 'drift', label: 'Drift', content: <DriftTab jobs={list} jobId={jobId} onJob={setJobId} /> });
  if (reconcile) tabs.push({ id: 'reconcile', label: 'Reconcile', content: <ReconcileTab jobs={list} jobId={jobId} onJob={setJobId} /> });

  return (
    <div>
      <PageHeader title="Replication" subtitle="Managed replication from JDBC sources into Iceberg" />
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
    </div>
  );
}
