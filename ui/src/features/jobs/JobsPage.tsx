import { Route, Routes } from 'react-router-dom';
import { EmptyState } from '../../shell/components';
import { JobList } from './JobList';
import { JobCreate, JobDetail } from './JobDetail';
import { RunsList } from './RunsList';
import { RunDetail } from './RunDetail';
import './jobs.css';

/** Mounted at workflows/jobs/*. Static segments (new, runs) outrank the :id route. */
export default function JobsPage() {
  return (
    <Routes>
      <Route index element={<JobList />} />
      <Route path="new" element={<JobCreate />} />
      <Route path="runs" element={<RunsList />} />
      <Route path="runs/:runId" element={<RunDetail />} />
      <Route path=":id" element={<JobDetail />} />
      <Route path="*" element={<EmptyState title="Page not found" />} />
    </Routes>
  );
}
