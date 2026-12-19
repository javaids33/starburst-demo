import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, ErrorState, KeyValueList, Spinner, StatusBadge } from '../../shell/components';
import type { About } from './model';

export function AboutTab() {
  const about = useQuery({
    queryKey: ['settings', 'about'],
    queryFn: () => api.get<About>('/settings/about'),
    retry: false,
  });

  if (about.isLoading) return <Spinner label="Loading version information" />;
  if (about.error) return <ErrorState error={about.error} onRetry={() => void about.refetch()} />;
  const a = about.data;
  if (!a) return <EmptyState title="No information" />;

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <KeyValueList
        items={[
          { label: 'Trino Console API', value: a.versions.console_api },
          { label: 'Trino', value: a.versions.trino ?? 'unavailable' },
          { label: 'Environment', value: a.environment },
          { label: 'Auth mode', value: a.auth_mode },
          { label: 'Features loaded', value: `${a.features_ok} of ${a.features.length}` },
        ]}
      />
      <div>
        <h3 className="sk-h3">Features</h3>
        <table className="sk-table" style={{ width: '100%' }}>
          <thead>
            <tr>
              <th style={{ textAlign: 'left' }}>Feature</th>
              <th style={{ textAlign: 'left' }}>Id</th>
              <th style={{ textAlign: 'left' }}>Status</th>
              <th style={{ textAlign: 'left' }}>Error</th>
            </tr>
          </thead>
          <tbody>
            {a.features.map((f) => (
              <tr key={f.id}>
                <td>{f.title}</td>
                <td>
                  <code>{f.id}</code>
                </td>
                <td>
                  <StatusBadge state={f.status} />
                </td>
                <td>{f.error ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div>
        <h3 className="sk-h3">Links</h3>
        <ul>
          <li>
            <a href={a.links.trino_ui} target="_blank" rel="noreferrer">
              Trino web UI
            </a>
          </li>
          <li>
            <a href={a.links.api_docs} target="_blank" rel="noreferrer">
              API documentation
            </a>
          </li>
        </ul>
      </div>
    </div>
  );
}
