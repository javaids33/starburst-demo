import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import notifyModules from '../index';
import AlertsPage from '../AlertsPage';
import RoutingPage from '../RoutingPage';
import { NotifyBell } from '../NotifyBell';
import { buildRegistry } from '../../../shell/registry';
import { findCollisions } from '../../../shell/routes';
import { _resetToasts } from '../../../shell/components';
import {
  describeMatch,
  channelFormToInput,
  emptyChannelForm,
  emptyRouteForm,
  routeFormToInput,
  traceLines,
  resolveAlertLink,
  unreadCountFrom,
  validateChannelForm,
  validateRouteForm,
} from '../model';

type Call = { method: string; path: string; query: URLSearchParams; body: unknown };
let calls: Call[] = [];

// Route table: key is 'METHOD /path'; value is the JSON body or a function of the request.
type Handler = Record<string, unknown | ((c: Call) => unknown)>;

function stubApi(handlers: Handler) {
  calls = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const u = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const call: Call = {
      method,
      path: u.pathname,
      query: u.searchParams,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(call);
    const key = `${method} ${u.pathname}`;
    if (!(key in handlers)) return new Response(JSON.stringify({ detail: 'not found' }), { status: 404 });
    const v = handlers[key];
    const body = typeof v === 'function' ? (v as (c: Call) => unknown)(call) : v;
    return new Response(JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

const features = [{ id: 'notify', title: 'Alerts', status: 'ok' }];

const inboxRows = [
  { id: 1, user_name: 'ana', team: 'growth', title: 'Freshness breach on orders', body: 'orders is stale', link: null, severity: 'critical', created_at: '2026-12-17T10:00:00Z', read_at: null },
  { id: 2, user_name: 'ana', team: 'growth', title: 'Job finished', body: null, link: null, severity: 'info', created_at: '2026-12-17T09:00:00Z', read_at: null },
];

const channels = {
  items: [
    { id: 10, name: 'growth-slack', team: 'growth', type: 'slack', config: { url_env: 'GROWTH_SLACK' }, enabled: true, auto: false },
    { id: 11, name: 'team:growth', team: 'growth', type: 'inapp', config: {}, enabled: true, auto: true },
  ],
  total: 2,
};

const routes = {
  items: [
    { id: 5, priority: 20, match: { kinds: ['freshness.breach'], severity_min: 'warning' }, target: 'owner', channel_id: null, throttle_minutes: 30, enabled: true },
    { id: 4, priority: 10, match: { team: 'growth' }, target: 'channel', channel_id: 10, throttle_minutes: 15, enabled: true },
  ],
  total: 2,
};

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/']}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  _resetToasts();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('module registration', () => {
  it('exports two pages at the contracted paths', () => {
    const paths = notifyModules.map((m) => m.path).sort();
    expect(paths).toEqual(['admin/alert-routing', 'observability/alerts']);
    expect(notifyModules.find((m) => m.path === 'observability/alerts')?.section).toBe('Observability');
    expect(notifyModules.find((m) => m.path === 'admin/alert-routing')?.section).toBe('Admin');
  });

  it('is accepted by the registry and has no route collisions', () => {
    const registry = buildRegistry({ '../features/notify/index.tsx': { default: notifyModules } });
    expect(registry.map((m) => m.id)).toEqual(['notify', 'notify-routing']);
    expect(findCollisions(registry)).toEqual([]);
  });
});

describe('inbox', () => {
  it('lists unread alerts and marks one read', async () => {
    stubApi({
      'GET /api/v1/features': features,
      'GET /api/v1/notify/inbox': { items: inboxRows, total: 2 },
      'POST /api/v1/notify/inbox/1/read': { ok: true },
    });
    wrap(<AlertsPage />);
    expect(await screen.findByText('Freshness breach on orders')).toBeTruthy();
    expect(calls.find((c) => c.path === '/api/v1/notify/inbox')?.query.get('unread')).toBe('true');

    // The first Mark read button belongs to the first inbox row (id 1).
    fireEvent.click(screen.getAllByRole('button', { name: 'Mark read' })[0]);
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/notify/inbox/1/read')).toBe(true));
  });

  it('shows the not-installed state when the notify feature is missing', async () => {
    stubApi({ 'GET /api/v1/features': [] });
    wrap(<AlertsPage />);
    expect(await screen.findByText('Alerts are not installed')).toBeTruthy();
  });
});

describe('outbox', () => {
  it('filters by status through the query string', async () => {
    stubApi({
      'GET /api/v1/features': features,
      'GET /api/v1/notify/inbox': { items: [], total: 0 },
      'GET /api/v1/notify/outbox': { items: [], total: 0 },
      'GET /api/v1/notify/channels': channels,
    });
    wrap(<AlertsPage />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Outbox' }));
    await waitFor(() => expect(calls.some((c) => c.path === '/api/v1/notify/outbox')).toBe(true));
    expect(calls.find((c) => c.path === '/api/v1/notify/outbox')?.query.get('status')).toBeNull();

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'dead' } });
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/v1/notify/outbox' && c.query.get('status') === 'dead')).toBe(true),
    );
  });
});

describe('routing admin', () => {
  it('lists routes in priority order with a readable match', async () => {
    stubApi({
      'GET /api/v1/features': features,
      'GET /api/v1/notify/channels': channels,
      'GET /api/v1/notify/routes': routes,
    });
    wrap(<RoutingPage />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Routes' }));
    await screen.findByText('team = growth');
    const text = document.body.textContent ?? '';
    // priority 10 (team growth) must render before priority 20 (freshness breach)
    expect(text.indexOf('team = growth')).toBeLessThan(text.indexOf('kind in [freshness.breach]'));
    expect(text).toContain('kind in [freshness.breach] and severity >= warning');
  });

  it('simulate posts the fqn and renders the ordered trace', async () => {
    stubApi({
      'GET /api/v1/features': features,
      'GET /api/v1/notify/channels': channels,
      'POST /api/v1/notify/simulate': {
        route_id: 4,
        steps: [
          { step: 'route', route_id: 4, priority: 10, matched: true, reason: 'all conditions match' },
          { step: 'target', target: 'team', via: 'route:4', team: 'growth', channels: ['growth-slack'] },
        ],
        deliveries: [{ channel: 'growth-slack', type: 'slack', recipient: null, via: 'route:4' }],
      },
    });
    wrap(<RoutingPage />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Simulate' }));
    fireEvent.change(screen.getByLabelText('FQN'), { target: { value: 'iceberg.sales.orders' } });
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'freshness.breach' } });
    fireEvent.click(screen.getByRole('button', { name: 'Simulate' }));

    const list = await screen.findByLabelText('Simulation trace');
    const items = within(list).getAllByRole('listitem');
    expect(items.map((li) => li.textContent)).toEqual([
      'Route 4 (priority 10) matched: all conditions match',
      'Target team (team growth) via route:4: growth-slack',
    ]);
    const deliveries = within(screen.getByLabelText('Simulated deliveries')).getAllByRole('listitem');
    expect(deliveries[0].textContent).toContain('growth-slack (slack)');
    const sent = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/notify/simulate');
    expect(sent?.body).toEqual({ fqn: 'iceberg.sales.orders', kind: 'freshness.breach', severity: 'warning' });
  });

  it('simulate shows the resolved recipient and warns when a route ignores contacts', async () => {
    stubApi({
      'GET /api/v1/features': features,
      'GET /api/v1/notify/channels': channels,
      'POST /api/v1/notify/simulate': {
        route_id: 3,
        steps: [],
        warnings: ["route 3 target 'team' ignores populated contact(s) oncall=gina; use target 'escalation'"],
        deliveries: [
          { channel: 'fin-email', type: 'email', recipient: null, display_recipient: 'fin@x.io', via: 'route:3' },
          { channel: null, type: 'inapp', recipient: 'gina', via: 'route:3:oncall' },
        ],
      },
    });
    wrap(<RoutingPage />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Simulate' }));
    fireEvent.change(screen.getByLabelText('FQN'), { target: { value: 'a.b.c' } });
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'k' } });
    fireEvent.click(screen.getByRole('button', { name: 'Simulate' }));
    const warn = await screen.findByLabelText('Routing warnings');
    expect(warn.textContent).toContain("ignores populated contact(s) oncall=gina");
    const items = within(screen.getByLabelText('Simulated deliveries')).getAllByRole('listitem');
    expect(items[0].textContent).toContain('fin-email (email) -> fin@x.io');
    expect(items[1].textContent).toContain('inbox (inapp) -> gina');
  });

  it('new routes default to the escalation target', () => {
    expect(emptyRouteForm().target).toBe('escalation');
  });

  it('channel form blocks saving without a name', async () => {
    stubApi({
      'GET /api/v1/features': features,
      'GET /api/v1/notify/channels': channels,
    });
    wrap(<RoutingPage />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Channels' }));
    fireEvent.click(await screen.findByRole('button', { name: 'New channel' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Name is required.')).toBeTruthy();
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/notify/channels')).toBe(false);
  });
});

describe('topbar bell', () => {
  it('shows the unread count when installed', async () => {
    stubApi({
      'GET /api/v1/features': features,
      'GET /api/v1/notify/inbox/count': { count: 3 },
    });
    wrap(<NotifyBell />);
    expect(await screen.findByTestId('notify-unread')).toHaveTextContent('3');
    expect(calls.some((c) => c.path === '/api/v1/notify/inbox/count')).toBe(true);
  });

  it('renders nothing when the feature is not installed', async () => {
    stubApi({ 'GET /api/v1/features': [] });
    const { container } = wrap(<NotifyBell />);
    await waitFor(() => expect(calls.some((c) => c.path === '/api/v1/features')).toBe(true));
    expect(container.querySelector('button')).toBeNull();
    expect(calls.some((c) => c.path === '/api/v1/notify/inbox/count')).toBe(false);
  });
});

describe('pure helpers', () => {
  it('reads the unread count from a number or an object', () => {
    expect(unreadCountFrom(4)).toBe(4);
    expect(unreadCountFrom({ count: 2 })).toBe(2);
    expect(unreadCountFrom({ unread: 7 })).toBe(7);
    expect(unreadCountFrom(undefined)).toBe(0);
  });

  it('maps legacy incident links to the UI route', () => {
    expect(resolveAlertLink('/incidents/312')).toBe('/observability/incidents?id=312');
    expect(resolveAlertLink('/observability/incidents?id=3')).toBe('/observability/incidents?id=3');
    expect(resolveAlertLink(null)).toBeNull();
  });

  it('turns trace arrays into lines and leaves other shapes empty', () => {
    expect(traceLines([{ stage: 'match', result: 'ok' }, 'plain'])).toEqual(['match: ok', '"plain"']);
    expect(traceLines({ not: 'an array' })).toEqual([]);
  });

  it('validates channel and route forms', () => {
    expect(validateChannelForm(emptyChannelForm())).toBe('Name is required.');
    expect(validateChannelForm({ ...emptyChannelForm(), name: 'hooks' })).toBe('A webhook needs a URL or a URL env var.');
    expect(validateChannelForm({ ...emptyChannelForm(), name: 'hooks', url_env: 'HOOK' })).toBeNull();
    expect(validateRouteForm({ ...emptyRouteForm(), priority: 'x' })).toBe('Priority must be a number.');
    expect(validateRouteForm({ ...emptyRouteForm(), target: 'channel' })).toBe('Target "channel" needs a channel.');
  });

  it('omits empty match fields and parses recipient lists', () => {
    const input = routeFormToInput({ ...emptyRouteForm(), kinds: 'a.b, c.d', team: 'growth', channel_id: '10', priority: '5' });
    expect(input.match).toEqual({ kinds: ['a.b', 'c.d'], team: 'growth' });
    expect(input.channel_id).toBe(10);
    expect(input.priority).toBe(5);
    const ch = channelFormToInput({ ...emptyChannelForm(), name: ' hooks ', recipients: 'a@x.io, b@x.io\n', type: 'email' });
    expect(ch.name).toBe('hooks');
    expect(ch.config).toEqual({ recipients: ['a@x.io', 'b@x.io'] });
    expect(describeMatch({})).toBe('any alert');
  });
});
