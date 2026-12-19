import { useFeatures } from '../../shell/api';

export default function Welcome() {
  const { data, isLoading, error } = useFeatures();
  return (
    <div>
      <h2>Welcome to Trino Console</h2>
      <p className="sk-muted">An open data platform on Trino. Press Ctrl+K to jump to any page.</p>
      {isLoading && <div>Loading features...</div>}
      {error && <div className="sk-error">Could not reach the API.</div>}
      {data && (
        <ul>
          {data.map((f) => (
            <li key={f.id}>
              {f.title} <span className="sk-badge">{f.status}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
