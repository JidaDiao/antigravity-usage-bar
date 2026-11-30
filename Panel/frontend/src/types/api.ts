export type Role = 'viewer' | 'admin';
export type RangeKey = 'today' | '7d' | '30d' | 'month' | 'all' | 'custom';
export type SourceFilter = 'all' | 'App' | 'CLI';
export type CostCurrency = 'USD' | 'CNY';
export type CostSplitMode = 'total_tokens' | 'weighted_usage';
export type QuotaLevel = 'ok' | 'warning' | 'exceeded';

export interface AuthMeResponse {
  authenticated: boolean;
  role: Role | null;
  group_name: string;
  version: string;
}

export interface UsageTotals {
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  total_tokens: number;
  cache_share: number | null;
  responses: number;
  tool_calls: number;
  user_prompts: number;
}

export interface QuotaStatus {
  used: number;
  limit: number;
  ratio: number;
  level: QuotaLevel;
}

export interface SeriesBucket extends UsageTotals {
  key: string;
  label: string;
  detail_label: string;
  is_current: boolean;
  is_future: boolean;
  by_member: Record<string, number>;
}

export interface UsageSeries {
  unit: 'hour' | 'day' | 'week';
  buckets: SeriesBucket[];
}

export interface TopModelSummary {
  model: string | null;
  display_name: string;
  total_tokens: number;
}

export interface MemberOverviewItem {
  id: number;
  name: string;
  custom_name: string | null;
  email: string | null;
  has_email: boolean;
  color: string;
  device_count: number;
  online_device_count: number;
  is_online: boolean;
  last_seen_at: string | null;
  share: number;
  cost_share: number;
  estimated_cost: number | null;
  top_models: TopModelSummary[];
  daily_quota: QuotaStatus | null;
  monthly_quota: QuotaStatus | null;
  usage: UsageTotals;
}

export interface ModelBreakdownItem extends UsageTotals {
  model: string | null;
  display_name: string;
  share: number;
}

export interface SourceBreakdownItem extends UsageTotals {
  source: 'App' | 'CLI';
  share: number;
}

export interface DeviceItem {
  device_id: string;
  member_id: number;
  member_name: string;
  member_color: string;
  manual_member_override: boolean;
  label: string | null;
  display_name: string;
  hostname: string;
  platform: string;
  os_version: string;
  arch: string;
  client_kind: string;
  client_version: string;
  account_email: string | null;
  account_name: string | null;
  account_source: 'live' | 'cached' | 'none';
  account_observed_at: string | null;
  last_sent_at: string;
  last_received_at: string;
  last_trigger: string;
  file_count: number;
  read_failures: number;
  is_online: boolean;
  has_pre_window_history: boolean;
  local_all_tokens: number | null;
  usage: UsageTotals;
}

export interface OverviewResponse {
  generated_at: string;
  timezone: string;
  range: {
    key: RangeKey;
    from: string;
    to: string;
    chart_unit: 'hour' | 'day' | 'week';
  };
  source: SourceFilter;
  group: {
    name: string;
    monthly_plan_cost: number | null;
    cost_currency: CostCurrency;
    cost_split_mode: CostSplitMode;
    daily_member_token_limit: number | null;
    monthly_member_token_limit: number | null;
    group_monthly_token_limit: number | null;
    group_monthly_quota: QuotaStatus | null;
    online_threshold_minutes: number;
  };
  fleet: {
    member_count: number;
    active_member_count: number;
    device_count: number;
    online_device_count: number;
  };
  overall: UsageTotals;
  series: UsageSeries;
  members: MemberOverviewItem[];
  models: ModelBreakdownItem[];
  sources: SourceBreakdownItem[];
  devices: DeviceItem[];
}

export interface MemberDetailResponse {
  member: {
    id: number;
    name: string;
    custom_name: string | null;
    display_name: string | null;
    account_name: string | null;
    email: string | null;
    has_email: boolean;
    color: string;
    is_hidden: boolean;
    daily_token_limit: number | null;
    monthly_token_limit: number | null;
    daily_quota: QuotaStatus | null;
    monthly_quota: QuotaStatus | null;
  };
  range: {
    key: RangeKey;
    from: string;
    to: string;
    chart_unit: 'hour' | 'day' | 'week';
  };
  source: SourceFilter;
  overall: UsageTotals;
  series: UsageSeries;
  devices: DeviceItem[];
  models: ModelBreakdownItem[];
  sources: SourceBreakdownItem[];
}

export interface SetupGuideResponse {
  group_name: string;
  push_url: string;
  protocol_version: number;
  recommended_interval_minutes: number;
  token_visible: boolean;
  group_token: string | null;
  import_uri: string | null;
  linux_import_command: string;
  linux_config_command: string;
  linux_push_command: string;
}

export interface AdminSettings {
  group_name: string;
  monthly_plan_cost: number | null;
  cost_currency: CostCurrency;
  cost_split_mode: CostSplitMode;
  daily_member_token_limit: number | null;
  monthly_member_token_limit: number | null;
  group_monthly_token_limit: number | null;
  online_threshold_minutes: number;
  expose_group_token_to_viewers: boolean;
  group_ingest_token: string;
  group_ingest_token_preview: string;
  updated_at: string;
}

export interface AdminMemberItem {
  id: number;
  name: string;
  custom_name: string | null;
  display_name: string | null;
  account_name: string | null;
  email: string | null;
  fallback_key: string | null;
  color: string;
  daily_token_limit: number | null;
  monthly_token_limit: number | null;
  is_hidden: boolean;
  device_count: number;
  online_device_count: number;
  created_at: string;
  updated_at: string;
}

export interface AdminDeviceItem {
  device_id: string;
  member_id: number;
  member_name: string;
  member_color: string;
  manual_member_override: boolean;
  label: string | null;
  display_name: string;
  hostname: string;
  platform: string;
  os_version: string;
  arch: string;
  client_kind: string;
  client_version: string;
  account_email: string | null;
  account_source: string;
  last_received_at: string;
  last_trigger: string;
  is_online: boolean;
}

export interface PushTokenItem {
  id: number;
  name: string;
  token_prefix: string;
  bound_member_id: number | null;
  bound_member_name: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  created_at: string;
}

export interface AdminTokensResponse {
  group_token: string;
  group_token_preview: string;
  tokens: PushTokenItem[];
}

export interface IngestEventItem {
  event_id: string;
  device_id: string;
  member_id: number | null;
  trigger: string;
  sent_at: string;
  received_at: string;
  status: string;
  token_label: string;
  device_name: string;
  member_name: string | null;
}
