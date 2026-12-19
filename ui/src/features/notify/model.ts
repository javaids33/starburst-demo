// Types and pure helpers for the notify API (/api/v1/notify). The API owns the shapes; these mirror
// the columns in docs/features/notify_api.md.

export interface ListResponse<T> {
  items: T[];
  total: number;
}

export const CHANNEL_TYPES = ['webhook', 'slack', 'email', 'inapp'] as const;
export type ChannelType = (typeof CHANNEL_TYPES)[number];

export const ROUTE_TARGETS = ['escalation', 'owner', 'oncall', 'support_channel', 'team', 'channel'] as const;
export type RouteTarget = (typeof ROUTE_TARGETS)[number];

/** What each target resolves to, shown beside the route target. */
export const TARGET_HINTS: Record<RouteTarget, string> = {
  escalation: 'oncall, then support_channel, then owner, then team (first that resolves)',
  owner: 'owner and the team channels; ignores oncall and support_channel',
  oncall: 'the oncall contact only',
  support_channel: 'the support_channel contact only',
  team: 'the team channels only; ignores oncall, support_channel and owner contacts',
  channel: 'one fixed channel; ignores every contact',
};

/** Targets that skip the oncall/support contacts set on tables. */
export const CONTACT_BLIND_TARGETS: readonly RouteTarget[] = ['team', 'owner', 'channel'];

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

export interface SimulateStep {
  step?: string;
  matched?: boolean;
  reason?: string;
  route_id?: number;
  target?: string;
  team?: string;
  channels?: string[];
  [k: string]: unknown;
}

export interface SimulateDelivery {
  channel: string;
  type: string;
  recipient: string | null;
  /** Who receives it: the named person, else the channel's configured addresses. */
  display_recipient?: string | null;
  via?: string;
}

/** One line per delivery: channel (type) -> who receives it, and the route that chose it. */
export function deliveryLabel(d: SimulateDelivery): string {
  const who = d.display_recipient ?? d.recipient;
  return `${d.channel ?? 'inbox'} (${d.type})${who ? ` -> ${who}` : ''}`;
}

export interface SimulateResult {
  route_id?: number | null;
  contacts?: Record<string, string | null>;
  steps?: SimulateStep[];
  warnings?: string[];
  deliveries?: SimulateDelivery[];
  /** Legacy shape, still rendered when present. */
  trace?: unknown;
}

/** Incident links stored by older builds point at /incidents/<id>; the UI route is /observability/incidents. */
export function resolveAlertLink(link: string | null | undefined): string | null {
  if (!link) return null;
  const m = /^\/incidents(?:\/(\d+))?\/?$/.exec(link);
  if (m) return m[1] ? `/observability/incidents?id=${m[1]}` : '/observability/incidents';
  return link;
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
  target: 'escalation',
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

/** One readable line per simulation step from the API (`steps`). */
export function stepLines(steps: SimulateStep[] | undefined): string[] {
  return (steps ?? []).map((s) => {
    if (s.step === 'route') {
      return `Route ${s.route_id ?? '?'} (priority ${s.priority ?? '?'}) ${s.matched ? 'matched' : 'did not match'}${s.reason ? `: ${s.reason}` : ''}`;
    }
    if (s.step === 'target') {
      const chans = s.channels?.length ? s.channels.join(', ') : 'no channels';
      return `Target ${s.target ?? '?'}${s.team ? ` (team ${s.team})` : ''} via ${s.via ?? 'default'}: ${chans}`;
    }
    return traceLines([s])[0] ?? '';
  });
}
