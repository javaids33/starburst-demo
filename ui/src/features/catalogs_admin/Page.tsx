import { Route, Routes } from 'react-router-dom';
import { EmptyState, Spinner } from '../../shell/components';
import { useFeatureInstalled, useFeatures } from '../../shell/api';
import CatalogDetail from './DetailPage';
import CatalogList from './ListPage';
import CatalogWizard from './Wizard';

/** Mounted at admin/catalogs/*. */
export default function CatalogAdminPage() {
  const { isLoading } = useFeatures();
  const installed = useFeatureInstalled('catalogs_admin');
  if (isLoading) return <Spinner label="Loading" />;
  if (!installed) {
    return (
      <EmptyState
        title="Catalog admin is not available"
        description="The catalogs_admin API is not installed or failed to load. Check the feature status on the API."
      />
    );
  }
  return (
    <Routes>
      <Route index element={<CatalogList />} />
      <Route path="new" element={<CatalogWizard />} />
      <Route path=":name" element={<CatalogDetail />} />
    </Routes>
  );
}
