import { EmptyState, PageHeader, Tabs } from '../../shell/components';
import { useFeatureInstalled } from '../../shell/api';
import ChecklistTab from './ChecklistTab';
import DiffTab from './DiffTab';

export default function BundleToolsPage() {
  const hasExport = useFeatureInstalled('bundle_export');
  return (
    <div>
      <PageHeader
        title="Promotion diff"
        subtitle="Compare two bundles, or a stored bundle against this environment's live state, and list what must travel with the media."
      />
      {!hasExport ? (
        <EmptyState title="Promotion export is not installed" description="The bundle_export feature provides the bundles this page compares." />
      ) : (
        <Tabs
          urlParam="tab"
          tabs={[
            { id: 'diff', label: 'Diff', content: <DiffTab /> },
            { id: 'checklist', label: 'Checklist', content: <ChecklistTab /> },
          ]}
        />
      )}
    </div>
  );
}
