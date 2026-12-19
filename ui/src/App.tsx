import { Suspense, useMemo } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useEffect } from 'react';
import { loadModules, visibleModules } from './shell/registry';
import { findCollisions, toRoutePath } from './shell/routes';
import { setUnauthorizedHandler } from './shell/api';
import { Layout } from './shell/layout/Layout';
import { ErrorBoundary } from './shell/layout/ErrorBoundary';
import { NotFound } from './shell/layout/NotFound';
import type { FeatureModule } from './shell/types';

const queryClient = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } });

function Page({ m }: { m: FeatureModule }) {
  const { pathname } = useLocation();
  return (
    <ErrorBoundary resetKey={pathname}>
      <Suspense fallback={<div className="sk-center">Loading...</div>}>{m.element}</Suspense>
    </ErrorBoundary>
  );
}

function Home({ modules }: { modules: FeatureModule[] }) {
  const query = modules.find((m) => m.path === 'query' || m.path === 'query/*');
  const first = query ?? visibleModules(modules)[0];
  if (!first) return <NotFound />;
  return <Navigate to={toRoutePath(first.path.replace(/\/?\*$/, ''))} replace />;
}

export function AppRoutes({ modules }: { modules: FeatureModule[] }) {
  const navigate = useNavigate();
  useEffect(() => {
    setUnauthorizedHandler(() => navigate('/login'));
    return () => setUnauthorizedHandler(null);
  }, [navigate]);
  useEffect(() => {
    const c = findCollisions(modules);
    if (c.length) console.warn('[routes] collisions', c);
  }, [modules]);
  return (
    <Routes>
      <Route element={<Layout modules={modules} />}>
        <Route index element={<Home modules={modules} />} />
        {modules.map((m) => (
          <Route key={m.id} path={toRoutePath(m.path)} element={<Page m={m} />} />
        ))}
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

export default function App({ modules: given }: { modules?: FeatureModule[] }) {
  const modules = useMemo(() => given ?? loadModules(), [given]);
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes modules={modules} />
      </BrowserRouter>
    </QueryClientProvider>
  );
}
