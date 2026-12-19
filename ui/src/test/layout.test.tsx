import { describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { lazy } from 'react';
import { mockFetch, mod, renderApp } from './helpers';
import { registerTopbarItem, resetExtensions } from '../shell/extensions';
import Welcome from '../features/welcome';

const settings = { env: 'dev', public_trino_url: 'http://localhost:8080', auth_mode: 'header' };
const base = { '/api/v1/settings/public': settings, '/api/v1/features': [] };

describe('layout', () => {
  it('shows sections, children under parents, env badge and Trino UI link', async () => {
    mockFetch(base);
    renderApp([
      mod({ id: 'q', title: 'Editor', section: 'Query', path: 'query' }),
      mod({ id: 'p', title: 'Parent', section: 'Admin' }),
      mod({ id: 'c', title: 'Child', section: 'Admin', parent: 'p' }),
    ]);
    expect(await screen.findByText('dev')).toBeInTheDocument();
    const nav = screen.getByRole('navigation');
    expect(nav).toHaveTextContent('Query');
    expect(nav).toHaveTextContent('Admin');
    expect(screen.getByText('Child').closest('a')).toHaveClass('child');
    expect(screen.getByRole('link', { name: 'Trino UI' })).toHaveAttribute('href', 'http://localhost:8080/ui');
  });

  it('/ redirects to /query when present; unknown deep link shows NotFound', async () => {
    mockFetch(base);
    renderApp([mod({ id: 'q', title: 'Editor', section: 'Query', path: 'query' })], '/');
    expect(await screen.findByText('page q')).toBeInTheDocument();
    renderApp([mod({ id: 'q', section: 'Query', path: 'query' })], '/no/such/page');
    expect(await screen.findByText('Not found')).toBeInTheDocument();
  });

  it('theme toggle persists', async () => {
    mockFetch(base);
    renderApp([mod({ id: 'q', section: 'Query', path: 'query' })]);
    await userEvent.click(await screen.findByRole('button', { name: 'Toggle theme' }));
    const t = localStorage.getItem('starkey.theme');
    expect(['light', 'dark']).toContain(t);
    expect(document.documentElement.getAttribute('data-theme')).toBe(t);
  });

  it('Ctrl+K opens the palette and Enter navigates', async () => {
    mockFetch(base);
    renderApp([mod({ id: 'q', section: 'Query', path: 'query' }), mod({ id: 'zed', title: 'Zed Page', section: 'Admin', path: 'admin/zed' })]);
    await screen.findByText('dev');
    await userEvent.keyboard('{Control>}k{/Control}');
    const input = await screen.findByLabelText('Search pages');
    await userEvent.type(input, 'zed{Enter}');
    expect(await screen.findByText('page zed')).toBeInTheDocument();
  });

  it('user menu stores the name and notes unverified identity (header mode)', async () => {
    mockFetch(base);
    renderApp([mod({ id: 'q', section: 'Query', path: 'query' })]);
    await userEvent.click(await screen.findByRole('button', { name: 'anonymous' }));
    expect(screen.getByText(/identity unverified/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('User name'), 'bob');
    expect(localStorage.getItem('starkey.user')).toBe('bob');
  });

  it('warns when top-level entries exceed 25', async () => {
    mockFetch(base);
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    renderApp(Array.from({ length: 26 }, (_, i) => mod({ id: `m${i}`, section: 'Query', path: i === 0 ? 'query' : `p${i}` })));
    await waitFor(() => expect(warn.mock.calls.some((c) => String(c[0]).includes('top-level nav entries'))).toBe(true));
  });

  it('renders topbar slot items', async () => {
    resetExtensions();
    registerTopbarItem({ id: 'hello', Component: () => <span>topbar-hello</span> });
    mockFetch(base);
    renderApp([mod({ id: 'q', section: 'Query', path: 'query' })]);
    expect(await screen.findByText('topbar-hello')).toBeInTheDocument();
    resetExtensions();
  });

  it('an erroring page is contained by the ErrorBoundary', async () => {
    mockFetch(base);
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const Boom = lazy(async () => ({ default: () => { throw new Error('kaboom'); } }));
    renderApp([mod({ id: 'q', section: 'Query', path: 'query', element: <Boom /> })], '/query');
    expect(await screen.findByRole('alert')).toHaveTextContent('kaboom');
  });
});

describe('welcome', () => {
  it('is a valid Query module', () => {
    expect(Welcome.section).toBe('Query');
    expect(Welcome.path).toBe('welcome');
  });
});
