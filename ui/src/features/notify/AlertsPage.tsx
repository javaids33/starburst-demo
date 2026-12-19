import { PageHeader, Tabs } from '../../shell/components';
import InboxTab from './InboxTab';
import OutboxTab from './OutboxTab';
import { NotifyGate } from './Gate';

export default function AlertsPage() {
  return (
    <NotifyGate>
      <div>
        <PageHeader title="Alerts" subtitle="Your inbox and the delivery outbox for alerts sent by Trino Console" />
        <Tabs
          urlParam="tab"
          tabs={[
            { id: 'inbox', label: 'Inbox', content: <InboxTab /> },
            { id: 'outbox', label: 'Outbox', content: <OutboxTab /> },
          ]}
        />
      </div>
    </NotifyGate>
  );
}
