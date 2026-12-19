import { vi } from 'vitest';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactElement } from 'react';
import { AppRoutes } from '../App';
import type { FeatureModule } from '../shell/types';

export function mod(over: Partial<FeatureModule> & { id: string }): FeatureModule {
  return {
    title: over.id,
    section: 'Data',
    path: over.id,
    icon: 'x',
    element: <div>{`page ${over.id}`}</div>,
    ...over,
  };
}

export function mockFetch(routes: Record<string, unknown | ((init?: RequestInit) => unknown)>) {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const u = String(input);
    const key = Object.keys(routes).find((k) => u === k || u.startsWith(k + '?') || u.startsWith(k));
    if (!key) return new Response(JSON.stringify({ detail: 'not found' }), { status: 404 });
    const v = routes[key];
    const body = typeof v === 'function' ? (v as (i?: RequestInit) => unknown)(init) : v;
    if (body instanceof Response) return body;
    return new Response(JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

export function renderApp(modules: FeatureModule[], at = '/', ui?: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>{ui ?? <AppRoutes modules={modules} />}</MemoryRouter>
    </QueryClientProvider>,
  );
}
