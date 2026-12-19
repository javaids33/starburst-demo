import { PageHeader, Tabs } from '../../shell/components';
import { AboutTab } from './AboutTab';
import { ProfileTab } from './ProfileTab';
import { SessionTab } from './SessionTab';

export default function SettingsPage() {
  return (
    <div>
      <PageHeader
        title="Settings"
        subtitle="Your preferences, Trino session defaults and version information."
      />
      <Tabs
        urlParam="tab"
        tabs={[
          { id: 'profile', label: 'Profile', content: <ProfileTab /> },
          { id: 'session', label: 'Session properties', content: <SessionTab /> },
          { id: 'about', label: 'About', content: <AboutTab /> },
        ]}
      />
    </div>
  );
}
