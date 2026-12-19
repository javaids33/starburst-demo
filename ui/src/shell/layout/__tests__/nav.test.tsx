import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Layout } from '../Layout';
import type { FeatureModule } from '../../types';

const el = <div />;
const mods: FeatureModule[] = [
  { id: 'obs', title: 'Overview', section: 'Observability', path: 'observability', icon: 'o', element: el },
  { id: 'inc', title: 'Incidents', section: 'Observability', path: 'observability/incidents', icon: 'i', element: el, parent: 'obs' },
  { id: 'q', title: 'Query editor', section: 'Query', path: 'query', icon: 'q', element: el },
  { id: 'ask', title: 'Ask in English', section: 'Query', path: 'query/ask', icon: 'a', element: el, parent: 'q' },
  { id: 'jobs', title: 'Jobs', section: 'Workflows', path: 'workflows/jobs/*', icon: 'j', element: el },
  { id: 'wfo', title: 'Workflows overview', section: 'Workflows', path: 'workflows', icon: 'w', element: el, parent: 'jobs' },
  { id: 'mvs', title: 'Materialized views', section: 'Workflows', path: 'workflows/mvs/*', icon: 'm', element: el },
];

function active(path: string): string[] {
  globalThis.fetch = (() => Promise.reject(new Error('offline'))) as typeof fetch;
  const qc = new QueryClient();
  const { container, unmount } = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Layout modules={mods} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const out = Array.from(container.querySelectorAll('a.sk-nav-item.active')).map((a) => a.querySelector('.sk-nav-label')?.textContent ?? '');
  unmount();
  return out;
}

describe('nav active state', () => {
  it('highlights only the child on a child route', () => {
    expect(active('/observability/incidents')).toEqual(['Incidents']);
    expect(active('/query/ask')).toEqual(['Ask in English']);
  });
  it('a child whose path prefixes other items matches exactly', () => {
    expect(active('/workflows/mvs/3')).toEqual(['Materialized views']);
    expect(active('/workflows')).toEqual(['Workflows overview']);
  });
  it('highlights the parent on its own route', () => {
    expect(active('/observability')).toEqual(['Overview']);
  });
});
