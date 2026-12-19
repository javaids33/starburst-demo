import { PageHeader, Tabs } from '../../shell/components';
import { GroupsTab } from './GroupsTab';
import { SelectorsTab } from './SelectorsTab';

export default function ResourceGroupsPage() {
  return (
    <div>
      <PageHeader
        title="Resource groups"
        subtitle="Workload management: concurrency, queue and memory limits per group, and the selectors that route queries into them"
      />
      <Tabs
        urlParam="tab"
        tabs={[
          { id: 'groups', label: 'Groups', content: <GroupsTab /> },
          { id: 'selectors', label: 'Selectors', content: <SelectorsTab /> },
        ]}
      />
    </div>
  );
}
