import type {
  AdminAccountItem,
  AdminDeviceItem,
  AdminPoolItem,
  AdminSettings,
  AdminTokensResponse,
  AdminUserItem,
  AuthMeResponse,
  IngestEventItem,
  OverviewResponse,
  PoolDetailResponse,
  QuotaRuleAction,
  QuotaRuleItem,
  QuotaRuleMetric,
  QuotaRuleScopeType,
  QuotaRuleWindowKind,
  RangeKey,
  Role,
  SetupGuideResponse,
  SourceFilter,
  UserDetailResponse,
  ViewerPersonalDashboardResponse,
  ViewerUserIdentity,
} from '../types/api';

export interface CreateQuotaRulePayload {
  name: string;
  scope_type: QuotaRuleScopeType;
  device_id?: string;
  user_id?: number;
  account_id?: number;
  pool_id?: number;
  window_kind: QuotaRuleWindowKind;
  metric: QuotaRuleMetric;
  limit_value: number;
  warn_ratio: number;
  action: QuotaRuleAction;
  enabled: boolean;
  note?: string | null;
}

export interface UpdateQuotaRulePayload {
  name?: string;
  window_kind?: QuotaRuleWindowKind;
  metric?: QuotaRuleMetric;
  limit_value?: number;
  warn_ratio?: number;
  action?: QuotaRuleAction;
  enabled?: boolean;
  note?: string | null;
}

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
    const errObj = data as { error?: string; detail?: unknown } | null;
    const detailText =
      typeof errObj?.detail === 'string'
        ? errObj.detail
        : Array.isArray(errObj?.detail)
        ? errObj.detail
            .map((item) =>
              item && typeof item === 'object' && typeof (item as { msg?: unknown }).msg === 'string'
                ? (item as { msg: string }).msg
                : ''
            )
            .filter(Boolean)
            .join('；')
        : '';
    const msg =
      (typeof errObj?.error === 'string' && errObj.error) ||
      detailText ||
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
    request<{
      authenticated: boolean;
      role: Role;
      viewer_user: ViewerUserIdentity | null;
      group_name: string;
    }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ password, require_admin: requireAdmin }),
    }),

  getViewerUsers: () =>
    request<{ users: ViewerUserIdentity[] }>('/api/auth/viewer-users'),

  selectViewerUser: (payload: {
    user_id?: number;
    username?: string;
    create_if_missing?: boolean;
  }) =>
    request<{
      authenticated: boolean;
      role: Role;
      viewer_user: ViewerUserIdentity;
      created: boolean;
    }>('/api/auth/viewer-select', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  clearViewerUser: () =>
    request<{ ok: boolean; viewer_user: null }>('/api/auth/viewer-clear', { method: 'POST' }),

  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),

  getOverview: (params: { range: RangeKey; source: SourceFilter; from?: string; to?: string }) =>
    request<OverviewResponse>(`/api/dashboard/overview?${buildRangeQuery(params)}`),

  getMyDashboard: (params: { range: RangeKey; source: SourceFilter; from?: string; to?: string }) =>
    request<ViewerPersonalDashboardResponse>(`/api/dashboard/my?${buildRangeQuery(params)}`),

  getUserDetail: (
    userId: number,
    params: { range: RangeKey; source: SourceFilter; from?: string; to?: string }
  ) => request<UserDetailResponse>(`/api/dashboard/users/${userId}?${buildRangeQuery(params)}`),

  getPoolDetail: (
    poolId: number,
    params: { range: RangeKey; source: SourceFilter; from?: string; to?: string }
  ) => request<PoolDetailResponse>(`/api/dashboard/pools/${poolId}?${buildRangeQuery(params)}`),

  getSetupGuide: () => request<SetupGuideResponse>('/api/dashboard/setup-guide'),

  // Admin Settings
  getAdminSettings: () => request<AdminSettings>('/api/admin/settings'),

  updateAdminSettings: (payload: Record<string, unknown>) =>
    request<AdminSettings>('/api/admin/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  // Admin Users
  getAdminUsers: () =>
    request<{ users: AdminUserItem[]; color_options: string[] }>('/api/admin/users'),

  createAdminUser: (payload: Record<string, unknown>) =>
    request<AdminUserItem>('/api/admin/users', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAdminUser: (userId: number, payload: Record<string, unknown>) =>
    request<AdminUserItem>(`/api/admin/users/${userId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteAdminUser: (userId: number) =>
    request<{ ok: boolean; detached_devices: number }>(`/api/admin/users/${userId}`, {
      method: 'DELETE',
    }),

  mergeAdminUsers: (sourceUserId: number, targetUserId: number) =>
    request<{ ok: boolean; moved_devices: number; target_user_id: number }>('/api/admin/users/merge', {
      method: 'POST',
      body: JSON.stringify({ source_user_id: sourceUserId, target_user_id: targetUserId }),
    }),

  // Admin Subscription Pools
  getAdminPools: () =>
    request<{ pools: AdminPoolItem[]; plan_types: string[]; color_options: string[] }>('/api/admin/pools'),

  createAdminPool: (payload: Record<string, unknown>) =>
    request<{ id: number; name: string }>('/api/admin/pools', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAdminPool: (poolId: number, payload: Record<string, unknown>) =>
    request<{ ok: boolean }>(`/api/admin/pools/${poolId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteAdminPool: (poolId: number) =>
    request<{ ok: boolean; detached_accounts: number }>(`/api/admin/pools/${poolId}`, {
      method: 'DELETE',
    }),

  // Admin Accounts
  getAdminAccounts: () =>
    request<{ accounts: AdminAccountItem[]; role_options: string[] }>('/api/admin/accounts'),

  createAdminAccount: (payload: Record<string, unknown>) =>
    request<{ id: number; email: string }>('/api/admin/accounts', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAdminAccount: (accountId: number, payload: Record<string, unknown>) =>
    request<{ ok: boolean; auto_claimed_devices?: number }>(`/api/admin/accounts/${accountId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteAdminAccount: (accountId: number) =>
    request<{ ok: boolean }>(`/api/admin/accounts/${accountId}`, {
      method: 'DELETE',
    }),

  // Admin Devices
  getAdminDevices: () => request<{ devices: AdminDeviceItem[] }>('/api/admin/devices'),

  updateAdminDevice: (deviceId: string, payload: Record<string, unknown>) =>
    request<{ ok: boolean; reattributed_rows: number }>(`/api/admin/devices/${encodeURIComponent(deviceId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteAdminDevice: (deviceId: string) =>
    request<{ ok: boolean }>(`/api/admin/devices/${encodeURIComponent(deviceId)}`, {
      method: 'DELETE',
    }),

  // Admin Tokens & Events
  getAdminTokens: () => request<AdminTokensResponse>('/api/admin/tokens'),

  createAdminToken: (name: string, boundUserId: number | null) =>
    request<{
      id: number;
      name: string;
      token: string;
      token_prefix: string;
      import_uri: string;
      linux_import_command: string;
    }>('/api/admin/tokens', {
      method: 'POST',
      body: JSON.stringify({ name, bound_user_id: boundUserId }),
    }),

  revokeAdminToken: (tokenId: number) =>
    request<{ ok: boolean }>(`/api/admin/tokens/${tokenId}`, { method: 'DELETE' }),

  rotateGroupToken: () =>
    request<{ group_token: string; group_token_preview: string; updated_at: string }>(
      '/api/admin/tokens/rotate-group',
      { method: 'POST' }
    ),

  getAdminEvents: (limit = 50) => request<{ events: IngestEventItem[] }>(`/api/admin/events?limit=${limit}`),

  // Admin Quota Guard Rules
  getAdminQuotaRules: () => request<{ rules: QuotaRuleItem[] }>('/api/admin/quota-rules'),

  createAdminQuotaRule: (payload: CreateQuotaRulePayload) =>
    request<QuotaRuleItem>('/api/admin/quota-rules', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAdminQuotaRule: (ruleId: number, payload: UpdateQuotaRulePayload) =>
    request<QuotaRuleItem>(`/api/admin/quota-rules/${ruleId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteAdminQuotaRule: (ruleId: number) =>
    request<{ ok: boolean }>(`/api/admin/quota-rules/${ruleId}`, { method: 'DELETE' }),
};
