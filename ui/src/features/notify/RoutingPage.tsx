import { PageHeader, Tabs } from '../../shell/components';
import ChannelsTab from './ChannelsTab';
import RoutesTab from './RoutesTab';
import SimulateTab from './SimulateTab';
import { NotifyGate } from './Gate';

const MAILPIT_URL = 'http://localhost:8025';

export default function RoutingPage() {
  return (
    <NotifyGate>
      <div>
        <PageHeader
          title="Alert routing"
          subtitle="Channels, routing rules and a dry-run simulator. Writes need admin."
          actions={
            <a className="sk-btn" href={MAILPIT_URL} target="_blank" rel="noreferrer">
              Mailpit (email sink)
            </a>
          }
        />
        <Tabs
          urlParam="tab"
          tabs={[
            { id: 'channels', label: 'Channels', content: <ChannelsTab /> },
            { id: 'routes', label: 'Routes', content: <RoutesTab /> },
            { id: 'simulate', label: 'Simulate', content: <SimulateTab /> },
          ]}
        />
      </div>
    </NotifyGate>
  );
}
