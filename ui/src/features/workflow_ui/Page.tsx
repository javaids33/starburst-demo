import { Route, Routes } from 'react-router-dom';
import { EmptyState } from '../../shell/components';
import { DagList } from './DagList';
import { DagEditor } from './DagEditor';
import { RunView } from './RunView';
import './workflow_ui.css';

/** Mounted at workflows/dags/*. */
export default function Page() {
  return (
    <Routes>
      <Route index element={<DagList />} />
      <Route path=":id/runs/:runId" element={<RunView />} />
      <Route path=":id" element={<DagEditor />} />
      <Route path="*" element={<EmptyState title="Page not found" />} />
    </Routes>
  );
}
