import { PageHeader, Tabs } from '../../shell/components';
import MappingsTab from './MappingsTab';
import ResolveTab from './ResolveTab';
import TeamsTab from './TeamsTab';
import UnmappedTab from './UnmappedTab';

export default function TeamsPage() {
  return (
    <div>
      <PageHeader title="Teams" subtitle="Teams, members and user, group, tag and source mappings" />
      <Tabs
        urlParam="tab"
        tabs={[
          { id: 'teams', label: 'Teams', content: <TeamsTab /> },
          { id: 'mappings', label: 'Mappings', content: <MappingsTab /> },
          { id: 'unmapped', label: 'Unmapped users', content: <UnmappedTab /> },
          { id: 'resolve', label: 'Resolve', content: <ResolveTab /> },
        ]}
      />
    </div>
  );
}
