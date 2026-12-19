import { Route, Routes } from 'react-router-dom';
import { EmptyState } from '../../shell/components';
import { MvList } from './MvList';
import { MvDetail } from './MvDetail';

/** Mounted at workflows/mvs/*. */
export default function ManagedMvPage() {
  return (
    <Routes>
      <Route index element={<MvList />} />
      <Route path=":id" element={<MvDetail />} />
      <Route path="*" element={<EmptyState title="Page not found" />} />
    </Routes>
  );
}
