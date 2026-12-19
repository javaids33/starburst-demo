import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export type AssertionType = 'non_empty' | 'row_count_between' | 'scalar_threshold';

export interface Assertion {
  type: AssertionType;
  min?: number;
  max?: number;
}

export interface Preview {
  fingerprint: string;
  owner: string;
  fqn: string;
  sample_sql: string;
  query_type: string;
  suggested_cron: string;
}

export interface CreateBody {
  fingerprint: string;
  cron?: string;
  assertion: Assertion;
  notify_channel_id?: number;
}

export interface CreateResult {
  check_id: number;
  schedule_id: string | null;
  fqn: string;
  name: string;
  kind: string;
  cron: string;
  owner: string;
  subscription_id: string | null;
  warnings: string[];
}

export interface Channel {
  id: number;
  name: string;
  type: string;
}

export const usePreview = (fingerprint: string) =>
  useQuery({
    queryKey: ['profile_to_check', 'preview', fingerprint],
    queryFn: () => api.get<Preview>('/profile_to_check/from-fingerprint', { fingerprint }),
    enabled: fingerprint.length > 0,
    retry: false,
  });

export const createCheck = (body: CreateBody) => api.post<CreateResult>('/profile_to_check/from-fingerprint', body);

export const useChannels = (enabled: boolean) =>
  useQuery({
    queryKey: ['profile_to_check', 'channels'],
    queryFn: async () => {
      const res = await api.get<{ items?: Channel[] } | Channel[]>('/notify/channels');
      return Array.isArray(res) ? res : (res.items ?? []);
    },
    enabled,
    retry: false,
  });

/** Hour (0-23) from a '0 H * * *' style cron; falls back to 8 (a sensible business-hours default). */
export function hourOf(cron: string | undefined): number {
  const h = Number((cron ?? '').trim().split(/\s+/)[1]);
  return Number.isInteger(h) && h >= 0 && h <= 23 ? h : 8;
}

export type Preset = 'hourly' | 'daily' | 'weekly';

export function presetCron(preset: Preset, hour: number, dow: number): string {
  if (preset === 'hourly') return '0 * * * *';
  if (preset === 'daily') return `0 ${hour} * * *`;
  return `0 ${hour} * * ${dow}`;
}

/** Builds the assertion from the picker. Returns an error message instead when the input is incomplete. */
export function buildAssertion(type: AssertionType, min: string, max: string): { assertion?: Assertion; error?: string } {
  const lo = min.trim() === '' ? undefined : Number(min);
  const hi = max.trim() === '' ? undefined : Number(max);
  if ((lo !== undefined && !Number.isFinite(lo)) || (hi !== undefined && !Number.isFinite(hi))) {
    return { error: 'Enter numbers for min and max.' };
  }
  if (type === 'non_empty') return { assertion: { type } };
  if (type === 'row_count_between') {
    if (lo === undefined && hi === undefined) return { error: 'Set a min, a max or both.' };
    if (lo !== undefined && hi !== undefined && lo > hi) return { error: 'Min must be at most max.' };
    return { assertion: { type, ...(lo !== undefined ? { min: lo } : {}), ...(hi !== undefined ? { max: hi } : {}) } };
  }
  if ((lo === undefined) === (hi === undefined)) return { error: 'Scalar threshold needs exactly one of min or max.' };
  return { assertion: { type, ...(lo !== undefined ? { min: lo } : { max: hi }) } };
}
