import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import LoginPage from '../LoginPage';
import UsersPage from '../UsersPage';
import mods from '../index';
import { buildRegistry } from '../../../shell/registry';

function wrap(ui: React.ReactElement, at = '/') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('auth feature', () => {
  it('registers a hidden login route and an Admin users page', () => {
    const reg = buildRegistry({ '../features/auth/index.tsx': { default: mods } });
    expect(reg.map((m) => [m.id, m.path, !!m.hidden])).toEqual([
      ['login', 'login', true],
      ['auth', 'admin/users', false],
    ]);
  });

  it('login posts credentials and navigates home', async () => {
    const f = mockFetch({ '/api/v1/auth/login': { user: 'admin', roles: ['admin'], auth_mode: 'session' } });
    wrap(
      <Routes>
        <Route path="/" element={<div>home</div>} />
        <Route path="/login" element={<LoginPage />} />
      </Routes>,
      '/login',
    );
    fireEvent.change(screen.getByLabelText('User'), { target: { value: 'admin' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('home')).toBeInTheDocument();
    const call = f.mock.calls.find((c) => String(c[0]).endsWith('/auth/login'));
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ user: 'admin', password: 'pw' });
  });

  it('login shows the error on 401', async () => {
    mockFetch({ '/api/v1/auth/login': new Response(JSON.stringify({ detail: 'invalid user or password' }), { status: 401 }) });
    wrap(<LoginPage />);
    fireEvent.change(screen.getByLabelText('User'), { target: { value: 'a' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'b' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('invalid user or password'));
  });

  it('users page lists users', async () => {
    mockFetch({
      '/api/v1/auth/users': {
        items: [{ user_name: 'carol', roles: ['user'], disabled: false, created_at: null }],
        total: 1,
      },
    });
    wrap(<UsersPage />);
    expect(await screen.findByText('carol')).toBeInTheDocument();
  });
});
