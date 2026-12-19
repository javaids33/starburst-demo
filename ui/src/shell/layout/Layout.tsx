import { useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Link, NavLink, Outlet, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { api, getUser, setAuthMode, USER_KEY } from '../api';
import { buildNav, MAX_TOP_LEVEL, topLevelCount } from '../registry';
import { extensionsVersion, getTopbarItems, subscribeExtensions } from '../extensions';
import { toRoutePath } from '../routes';
import type { FeatureModule, PublicSettings } from '../types';
import { useTheme } from './theme';
import { CommandPalette } from './CommandPalette';

const COLLAPSE_KEY = 'console.sidebar.collapsed';

function icon(m: FeatureModule): ReactNode {
  return typeof m.icon === 'string' ? <span aria-hidden>{m.icon}</span> : m.icon;
}

export function usePublicSettings() {
  return useQuery({
    queryKey: ['shell', 'settings-public'],
    queryFn: () => api.get<PublicSettings>('/settings/public'),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

function UserMenu({ settings }: { settings?: PublicSettings }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(getUser() ?? '');
  const session = settings?.auth_mode === 'session';
  const me = useQuery({
    queryKey: ['shell', 'me'],
    queryFn: () => api.get<{ user?: string; name?: string }>('/auth/me'),
    enabled: session,
    retry: false,
  });
  const save = (v: string) => {
    setName(v);
    try {
      if (v) localStorage.setItem(USER_KEY, v);
      else localStorage.removeItem(USER_KEY);
    } catch {
      /* ignore */
    }
  };
  const label = session ? (me.data?.user ?? me.data?.name ?? 'user') : name || 'anonymous';
  return (
    <div className="sk-menu-wrap">
      <button className="sk-btn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {label}
      </button>
      {open && (
        <div className="sk-menu" role="menu">
          {session ? (
            <>
              <div>{label}</div>
              <button
                className="sk-btn"
                onClick={async () => {
                  try {
                    await api.post('/auth/logout');
                  } finally {
                    window.location.assign('/login');
                  }
                }}
              >
                Log out
              </button>
            </>
          ) : (
            <>
              <label className="sk-muted" htmlFor="sk-user-input">User name</label>
              <input id="sk-user-input" value={name} placeholder="anonymous" onChange={(e) => save(e.target.value)} />
              <div className="sk-note">identity unverified: the name is sent as a header and is not authenticated.</div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function Layout({ modules }: { modules: FeatureModule[] }) {
  const settings = usePublicSettings();
  const [theme, toggleTheme] = useTheme();
  const navigate = useNavigate();
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(COLLAPSE_KEY) === '1';
    } catch {
      return false;
    }
  });
  const [paletteOpen, setPaletteOpen] = useState(false);
  useSyncExternalStore(subscribeExtensions, extensionsVersion);

  useEffect(() => {
    if (settings.data) setAuthMode(settings.data.auth_mode);
  }, [settings.data]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const nav = useMemo(() => buildNav(modules), [modules]);
  useEffect(() => {
    const n = topLevelCount(modules);
    if (n > MAX_TOP_LEVEL) console.warn(`[layout] ${n} top-level nav entries (max ${MAX_TOP_LEVEL}); nest some with 'parent'`);
  }, [modules]);

  const toggleCollapse = () => {
    setCollapsed((c) => {
      try {
        localStorage.setItem(COLLAPSE_KEY, c ? '0' : '1');
      } catch {
        /* ignore */
      }
      return !c;
    });
  };
  const trinoUrl = settings.data?.public_trino_url;
  const navPath = (m: FeatureModule) => toRoutePath(m.path.replace(/\/?\*$/, '').replace(/\/:[^/]+/g, ''));
  // A nav item whose path prefixes another item's path (e.g. 'workflows' vs 'workflows/mvs') matches exactly,
  // so only the most specific item is highlighted.
  const exact = (m: FeatureModule) => modules.some((o) => o !== m && navPath(o).startsWith(navPath(m).replace(/\/$/, '') + '/'));

  return (
    <div className="sk-app">
      <header className="sk-topbar">
        <button className="sk-btn sk-btn-ghost" aria-label="Toggle sidebar" onClick={toggleCollapse}>
          {'\u2630'}
        </button>
        <Link to="/" className="sk-logo">
          <span className="sk-logo-mark">{'\u2726'}</span>Trino Console
        </Link>
        <div className="sk-spacer" />
        {getTopbarItems().map((i) => (
          <i.Component key={i.id} />
        ))}
        {settings.data?.env && <span className="sk-badge sk-badge-env" title="Environment">{settings.data.env}</span>}
        <button className="sk-btn" onClick={() => setPaletteOpen(true)} title="Command palette (Ctrl+K)">
          Ctrl+K
        </button>
        <button className="sk-btn" onClick={toggleTheme} aria-label="Toggle theme" title={`Theme: ${theme}`}>
          {theme === 'dark' ? 'Light' : 'Dark'}
        </button>
        {trinoUrl && (
          <a className="sk-btn" href={trinoUrl.replace(/\/$/, '') + '/ui'} target="_blank" rel="noreferrer">
            Trino UI
          </a>
        )}
        <UserMenu settings={settings.data} />
      </header>
      <div className="sk-body">
        <nav className={'sk-sidebar' + (collapsed ? ' collapsed' : '')} aria-label="Main navigation">
          {nav.map((s) => (
            <div key={s.section}>
              <div className="sk-nav-section">{s.section}</div>
              {s.items.map(({ module: m, children }) => (
                <div key={m.id}>
                  <NavLink to={navPath(m)} end={children.length > 0 || exact(m)} className={({ isActive }) => 'sk-nav-item' + (isActive ? ' active' : '')} title={m.title}>
                    <span className="sk-nav-icon">{icon(m)}</span>
                    <span className="sk-nav-label">{m.title}</span>
                  </NavLink>
                  {children.map((c) => (
                    <NavLink key={c.id} to={navPath(c)} end={exact(c)} className={({ isActive }) => 'sk-nav-item child' + (isActive ? ' active' : '')}>
                      <span className="sk-nav-label">{c.title}</span>
                    </NavLink>
                  ))}
                </div>
              ))}
            </div>
          ))}
        </nav>
        <main className="sk-main">
          <Outlet />
        </main>
      </div>
      {paletteOpen && <CommandPalette modules={modules} onClose={() => setPaletteOpen(false)} onGo={(p) => { setPaletteOpen(false); navigate(p); }} />}
    </div>
  );
}
