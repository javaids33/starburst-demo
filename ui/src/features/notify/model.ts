// Types and pure helpers for the notify API (/api/v1/notify). The API owns the shapes; these mirror
// the columns in docs/features/notify_api.md.

export interface ListResponse<T> {
  items: T[];
  total: number;
}

export const CHANNEL_TYPES = ['webhook', 'slack', 'email', 'inapp'] as const;
export type ChannelType = (typeof CHANNEL_TYPES)[number];

export const ROUTE_TARGETS = ['owner', 'oncall', 'support_channel', 'team', 'channel'] as const;
export type RouteTarget = (typeof ROUTE_TARGETS)[number];

export const OUTBOX_STATUSES = ['pending', 'sent', 'failed', 'dead', 'suppressed'] as const;
export type OutboxStatus = (typeof OUTBOX_STATUSES)[number];

export const SEVERITIES = ['info', 'warning', 'critical'] as const;

export interface ChannelConfig {
  url_env?: string | null;
  url?: string | null;
  recipients?: string[];
}

export interface Channel {
  id: number;
  name: string;
  team: string | null;
  type: ChannelType;
  config: ChannelConfig;
  enabled: boolean;
  auto: boolean;
}

export type ChannelInput = Omit<Channel, 'id' | 'auto'> & { auto?: boolean };

export interface RouteMatch {
  kinds?: string[];
  severity_min?: string | null;
  fqn_prefix?: string | null;
  tag_key?: string | null;
  tag_value?: string | null;
  team?: string | null;
}

export interface Route {
  id: number;
  priority: number;
  match: RouteMatch;
  target: RouteTarget;
  channel_id: number | null;
  throttle_minutes: number;
  enabled: boolean;
}

export type RouteInput = Omit<Route, 'id'>;

export interface OutboxRow {
  id: number;
  dedup_key: string | null;
  channel_id: number | null;
  recipient: string | null;
  payload: Record<string, unknown> | null;
  status: OutboxStatus;
  attempts: number;
  next_attempt_at: string | null;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
}

export interface InboxRow {
  id: number;
  user_name: string;
  team: string | null;
  title: string;
  body: string | null;
  link: string | null;
  severity: string | null;
  created_at: string;
  read_at: string | null;
}

export interface SimulateInput {
  fqn: string;
  kind: string;
  severity: string;
}

export interface SimulateResult {
  trace: unknown;
}

export interface ChannelForm {
  name: string;
  team: string;
  type: ChannelType;
  enabled: boolean;
  url_env: string;
  url: string;
  recipients: string;
}

export const emptyChannelForm = (): ChannelForm => ({
  name: '',
  team: '',
  type: 'webhook',
  enabled: true,
  url_env: '',
  url: '',
  recipients: '',
});

/** Comma or newline separated list -> trimmed, non-empty items. */
export function parseList(text: string): string[] {
  return text
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function channelFormToInput(f: ChannelForm): ChannelInput {
  const config: ChannelConfig = {};
  if (f.url_env.trim()) config.url_env = f.url_env.trim();
  if (f.url.trim()) config.url = f.url.trim();
  const recipients = parseList(f.recipients);
  if (recipients.length) config.recipients = recipients;
  return {
    name: f.name.trim(),
    team: f.team.trim() || null,
    type: f.type,
    enabled: f.enabled,
    config,
  };
}

/** Returns an error message, or null when the form can be saved. */
export function validateChannelForm(f: ChannelForm): string | null {
  if (!f.name.trim()) return 'Name is required.';
  if (f.type === 'webhook' && !f.url.trim() && !f.url_env.trim()) return 'A webhook needs a URL or a URL env var.';
  return null;
}

export interface RouteForm {
  priority: string;
  target: RouteTarget;
  channel_id: string;
  throttle_minutes: string;
  enabled: boolean;
  kinds: string;
  severity_min: string;
  fqn_prefix: string;
  tag_key: string;
  tag_value: string;
  team: string;
}

export const emptyRouteForm = (): RouteForm => ({
  priority: '100',
  target: 'owner',
  channel_id: '',
  throttle_minutes: '30',
  enabled: true,
  kinds: '',
  severity_min: '',
  fqn_prefix: '',
  tag_key: '',
  tag_value: '',
  team: '',
});

export function routeToForm(r: Route): RouteForm {
  return {
    priority: String(r.priority),
    target: r.target,
    channel_id: r.channel_id == null ? '' : String(r.channel_id),
    throttle_minutes: String(r.throttle_minutes),
    enabled: r.enabled,
    kinds: (r.match.kinds ?? []).join(', '),
    severity_min: r.match.severity_min ?? '',
    fqn_prefix: r.match.fqn_prefix ?? '',
    tag_key: r.match.tag_key ?? '',
    tag_value: r.match.tag_value ?? '',
    team: r.match.team ?? '',
  };
}

const intOr = (s: string, fallback: number) => {
  const n = Number.parseInt(s, 10);
  return Number.isFinite(n) ? n : fallback;
};

/** Empty match fields are omitted so a route only matches on what the admin set. */
export function routeFormToInput(f: RouteForm): RouteInput {
  const match: RouteMatch = {};
  const kinds = parseList(f.kinds);
  if (kinds.length) match.kinds = kinds;
  if (f.severity_min) match.severity_min = f.severity_min;
  if (f.fqn_prefix.trim()) match.fqn_prefix = f.fqn_prefix.trim();
  if (f.tag_key.trim()) match.tag_key = f.tag_key.trim();
  if (f.tag_value.trim()) match.tag_value = f.tag_value.trim();
  if (f.team.trim()) match.team = f.team.trim();
  return {
    priority: intOr(f.priority, 100),
    target: f.target,
    channel_id: f.channel_id ? intOr(f.channel_id, 0) || null : null,
    throttle_minutes: intOr(f.throttle_minutes, 30),
    enabled: f.enabled,
    match,
  };
}

export function validateRouteForm(f: RouteForm): string | null {
  if (!Number.isFinite(Number.parseInt(f.priority, 10))) return 'Priority must be a number.';
  if (f.target === 'channel' && !f.channel_id) return 'Target "channel" needs a channel.';
  return null;
}

/** One-line summary of a route's match block for the routes table. */
export function describeMatch(m: RouteMatch): string {
  const parts: string[] = [];
  if (m.kinds?.length) parts.push(`kind in [${m.kinds.join(', ')}]`);
  if (m.severity_min) parts.push(`severity >= ${m.severity_min}`);
  if (m.fqn_prefix) parts.push(`fqn ^= ${m.fqn_prefix}`);
  if (m.tag_key) parts.push(`tag ${m.tag_key}${m.tag_value ? `=${m.tag_value}` : ''}`);
  if (m.team) parts.push(`team = ${m.team}`);
  return parts.length ? parts.join(' and ') : 'any alert';
}

/** The inbox count endpoint may answer with a bare number or an object; accept both. */
export function unreadCountFrom(data: unknown): number {
  if (typeof data === 'number') return data;
  if (data && typeof data === 'object') {
    const o = data as Record<string, unknown>;
    const v = o.count ?? o.unread;
    if (typeof v === 'number') return v;
  }
  return 0;
}

/** Trace steps may be an array of objects; show each as a line, anything else as JSON. */
export function traceLines(trace: unknown): string[] {
  if (!Array.isArray(trace)) return [];
  return trace.map((step) => {
    if (step && typeof step === 'object') {
      const o = step as Record<string, unknown>;
      const head = o.step ?? o.stage ?? o.rule ?? o.name;
      const detail = o.message ?? o.result ?? o.reason;
      if (head != null || detail != null) return [head, detail].filter((x) => x != null).map(String).join(': ');
    }
    return JSON.stringify(step);
  });
}
