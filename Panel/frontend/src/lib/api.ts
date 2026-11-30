import type {
  AdminDeviceItem,
  AdminMemberItem,
  AdminSettings,
  AdminTokensResponse,
  AuthMeResponse,
  IngestEventItem,
  MemberDetailResponse,
  OverviewResponse,
  RangeKey,
  Role,
  SetupGuideResponse,
  SourceFilter,
} from '../types/api';

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: 'same-origin',
    headers: {
      Accept: 'application/json',
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  let data: unknown = null;
  const contentType = res.headers.get('content-type') ?? '';
  if (contentType.includes('application/json')) {
    try {
      data = await res.json();
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    const errObj = data as { error?: string; detail?: string } | null;
    const msg =
      (typeof errObj?.error === 'string' && errObj.error) ||
      (typeof errObj?.detail === 'string' && errObj.detail) ||
      `请求失败 (${res.status})`;
    throw new ApiError(res.status, msg);
  }
  return data as T;
}

function buildRangeQuery(params: {
  range: RangeKey;
  source: SourceFilter;
  from?: string;
  to?: string;
}): string {
  const qs = new URLSearchParams();
  qs.set('range', params.range);
  qs.set('source', params.source);
  if (params.range === 'custom' && params.from && params.to) {
    qs.set('from', params.from);
    qs.set('to', params.to);
  }
  return qs.toString();
}

export const api = {
  getMe: () => request<AuthMeResponse>('/api/auth/me'),

  login: (password: string, requireAdmin = false) =>
    request<{ authenticated: boolean; role: Role; group_name: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ password, require_admin: requireAdmin }),
    }),

  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),

  getOverview: (params: { range: RangeKey; source: SourceFilter; from?: string; to?: string }) =>
    request<OverviewResponse>(`/api/dashboard/overview?${buildRangeQuery(params)}`),

  getMemberDetail: (
    memberId: number,
    params: { range: RangeKey; source: SourceFilter; from?: string; to?: string }
  ) => request<MemberDetailResponse>(`/api/dashboard/members/${memberId}?${buildRangeQuery(params)}`),

  getSetupGuide: () => request<SetupGuideResponse>('/api/dashboard/setup-guide'),

  // Admin APIs
  getAdminSettings: () => request<AdminSettings>('/api/admin/settings'),

  updateAdminSettings: (payload: Record<string, unknown>) =>
    request<AdminSettings>('/api/admin/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  getAdminMembers: () =>
    request<{ members: AdminMemberItem[]; color_options: string[] }>('/api/admin/members'),

  updateAdminMember: (memberId: number, payload: Record<string, unknown>) =>
    request<AdminMemberItem>(`/api/admin/members/${memberId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  mergeAdminMembers: (sourceMemberId: number, targetMemberId: number) =>
    request<{ ok: boolean; moved_devices: number; target_member_id: number }>('/api/admin/members/merge', {
      method: 'POST',
      body: JSON.stringify({ source_member_id: sourceMemberId, target_member_id: targetMemberId }),
    }),

  getAdminDevices: () => request<{ devices: AdminDeviceItem[] }>('/api/admin/devices'),

  rebindAdminDevice: (deviceId: string, memberId: number) =>
    request<{ ok: boolean }>(`/api/admin/devices/${encodeURIComponent(deviceId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ member_id: memberId, manual_override: true }),
    }),

  deleteAdminDevice: (deviceId: string) =>
    request<{ ok: boolean }>(`/api/admin/devices/${encodeURIComponent(deviceId)}`, {
      method: 'DELETE',
    }),

  getAdminTokens: () => request<AdminTokensResponse>('/api/admin/tokens'),

  createAdminToken: (name: string, boundMemberId: number | null) =>
    request<{
      id: number;
      name: string;
      token: string;
      token_prefix: string;
      import_uri: string;
      linux_import_command: string;
    }>('/api/admin/tokens', {
      method: 'POST',
      body: JSON.stringify({ name, bound_member_id: boundMemberId }),
    }),

  revokeAdminToken: (tokenId: number) =>
    request<{ ok: boolean }>(`/api/admin/tokens/${tokenId}`, { method: 'DELETE' }),

  rotateGroupToken: () =>
    request<{ group_token: string; group_token_preview: string; updated_at: string }>(
      '/api/admin/tokens/rotate-group',
      { method: 'POST' }
    ),

  getAdminEvents: (limit = 50) => request<{ events: IngestEventItem[] }>(`/api/admin/events?limit=${limit}`),
};
