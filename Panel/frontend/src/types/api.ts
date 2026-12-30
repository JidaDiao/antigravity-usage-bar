export type Role = 'viewer' | 'admin';
export type RangeKey = 'cycle' | '5h' | '24h' | 'today' | 'week' | '7d' | '30d' | 'month' | 'all' | 'custom';
export type SourceFilter = 'all' | 'App' | 'CLI';
export type CostCurrency = 'USD' | 'CNY';
export type CostSplitMode = 'total_tokens' | 'weighted_usage';
export type QuotaLevel = 'ok' | 'warning' | 'exceeded';
export type AccountRole = 'primary' | 'family_member' | 'standalone' | 'unknown';
export type PoolPlanType = 'ultra_20x' | 'ultra_5x' | 'ultra' | 'pro' | 'free' | 'custom';
export type ViewMode = 'users' | 'pools';
export type HistoryReattribMode = 'future_only' | 'backfill_unassigned' | 'reassign_all';
export type GuardFailMode = 'open' | 'closed';
export type QuotaRuleScopeType = 'device' | 'user' | 'account' | 'pool' | 'user_pool';
export type QuotaRuleWindowKind = '5h' | 'today' | 'week' | 'month';
export type QuotaRuleMetric = 'total_tokens' | 'weighted_usage';
export type QuotaRuleAction = 'warn' | 'block';
export type GuardDecision = 'disabled' | 'allow' | 'warn' | 'block';

export interface ViewerUserIdentity {
  id: number;
  name: string;
  color: string;
}

export interface AuthMeResponse {
  authenticated: boolean;
  role: Role | null;
  viewer_user: ViewerUserIdentity | null;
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

export interface LiveQuotaBucket {
  bucket_id: string;
  label: string;
  window: string;
  remaining_fraction: number;
  reset_time: string | null;
  is_expired: boolean;
  reset_in_seconds: number | null;
}

export interface LiveQuotaSnapshot {
  observed_at: string | null;
  age_seconds: number | null;
  source?: string | null;
  has_weekly_bucket?: boolean;
  observed_from_account_id: number | null;
  observed_from_email: string | null;
  observed_from_device_id: string | null;
  buckets: LiveQuotaBucket[];
  min_remaining_fraction?: number | null;
  mismatch_warning: boolean;
}

export interface WeeklyQuotaSegment {
  user_id: number | null;
  user_name: string;
  user_color: string;
  is_self: boolean;
  tokens: number;
  api_cost_usd: number;
  share_of_used: number;
  share_of_quota: number;
}

export type CycleState = 'active' | 'reset_idle' | 'exhausted' | 'calendar_week';

export interface PreviousCycleSummary {
  cycle_start: string;
  cycle_end: string;
  cycle_tokens: number;
  cycle_api_cost_usd: number;
  used_fraction: number;
  exhausted_at: string | null;
}

export interface WeeklyQuotaBucketBreakdown {
  cycle_state?: CycleState;
  is_exhausted?: boolean;
  exhausted_at?: string | null;
  previous_cycle?: PreviousCycleSummary | null;
  bucket_id: string;
  label: string;
  family: string;
  remaining_fraction: number;
  used_fraction: number;
  reset_time: string | null;
  is_expired: boolean;
  reset_in_seconds: number | null;
  cycle_start: string;
  cycle_reset_at?: string | null;
  cycle_source?: 'live_quota' | 'calendar_week' | null;
  cycle_tokens: number;
  cycle_api_cost_usd: number;
  estimated_full_week_tokens: number | null;
  estimated_full_week_api_cost_usd: number | null;
  low_confidence: boolean;
  unattributed_used_fraction: number;
  segments: WeeklyQuotaSegment[];
}

export interface FiveHourQuotaBucket {
  bucket_id: string;
  label: string;
  family: string;
  window: '5h';
  remaining_fraction: number;
  used_fraction: number;
  reset_time: string | null;
  is_expired: boolean;
  reset_in_seconds: number | null;
}

export interface WeeklyQuotaParticipantFamily {
  tokens: number;
  api_cost_usd: number;
  share_of_used: number;
  share_of_quota: number | null;
}

export interface WeeklyQuotaParticipant {
  user_id: number | null;
  user_name: string;
  user_color: string;
  is_self: boolean;
  cycle_tokens: number;
  cycle_api_cost_usd: number;
  share_of_used: number;
  share_of_weekly_quota: number | null;
  estimated_weekly_aa_cost: number | null;
  by_family: Record<string, WeeklyQuotaParticipantFamily>;
}

export interface WeeklyQuotaBreakdown {
  has_weekly_quota: boolean;
  observed_at: string | null;
  observed_from_email: string | null;
  mismatch_warning: boolean;
  cycle_start: string;
  cycle_end: string;
  cycle_reset_at?: string | null;
  cycle_source?: 'live_quota' | 'calendar_week' | null;
  has_multiple_cycles?: boolean;
  cycle_total_tokens: number;
  cycle_api_cost_usd: number;
  overall_used_fraction: number | null;
  overall_remaining_fraction: number | null;
  estimated_full_week_tokens: number | null;
  estimated_full_week_api_cost_usd: number | null;
  is_partial_estimate: boolean;
  low_confidence: boolean;
  weekly_subscription_cost: number | null;
  cost_currency: CostCurrency;
  effective_cost_per_million_tokens: number | null;
  buckets: WeeklyQuotaBucketBreakdown[];
  five_hour_buckets: FiveHourQuotaBucket[];
  participants: WeeklyQuotaParticipant[];
}

export interface SeriesBucket extends UsageTotals {
  key: string;
  label: string;
  detail_label: string;
  is_current: boolean;
  is_future: boolean;
  by_user: Record<string, number>;
  by_member: Record<string, number>;
  by_pool: Record<string, number>;
  by_account: Record<string, number>;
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

export interface CurrencyCostSummary {
  total: number;
  allocated: number;
  unallocated: number;
  pool_count: number;
  idle_pool_count: number;
}

export interface UserPoolWeeklyFamilyItem {
  family: string;
  label: string;
  cycle_state: CycleState;
  used_fraction: number;
  remaining_fraction: number;
  user_share_of_quota: number;
  user_share_of_used: number;
  user_tokens: number;
}

export interface UserPoolBadge {
  weekly_by_family?: UserPoolWeeklyFamilyItem[];
  pool_id: number | null;
  pool_name: string;
  pool_color: string;
  plan_type: PoolPlanType | null;
  total_tokens: number;
  pool_total_tokens: number;
  share: number;
  pool_share: number;
  pool_cost_share: number;
  share_of_user: number;
  weekly_quota_share?: number | null;
  pool_weekly_used_fraction?: number | null;
  pool_weekly_remaining_fraction?: number | null;
  estimated_cost: number | null;
  cost_currency: CostCurrency;
  cost_split_mode: CostSplitMode;
  pool_monthly_cost: number | null;
  pool_member_count: number;
  usage: UsageTotals;
}

export interface UserOverviewItem {
  id: number;
  name: string;
  color: string;
  note: string | null;
  device_count: number;
  online_device_count: number;
  account_count: number;
  subscribed_pool_count: number;
  is_online: boolean;
  last_seen_at: string | null;
  share: number;
  cost_share: number;
  estimated_cost: number | null;
  estimated_costs_by_currency: Record<string, number>;
  pools: UserPoolBadge[];
  top_models: TopModelSummary[];
  daily_quota: QuotaStatus | null;
  monthly_quota: QuotaStatus | null;
  usage: UsageTotals;
}

export interface UnassignedDevicesSummary {
  device_count: number;
  online_device_count: number;
  is_online: boolean;
  last_seen_at: string | null;
  share: number;
  estimated_cost: number | null;
  estimated_costs_by_currency?: Record<string, number>;
  usage: UsageTotals;
}

export interface PoolAccountItem {
  id: number;
  email: string | null;
  label: string | null;
  account_name: string | null;
  display_name: string;
  role: AccountRole;
  detected_tier_id?: string | null;
  detected_tier_name: string | null;
  inferred_plan_type?: PoolPlanType | null;
  tier_mismatch?: boolean;
  device_count: number;
  online_device_count: number;
  tokens_5h: number;
  tokens_week: number;
  share: number;
  live_quota: LiveQuotaSnapshot | null;
  usage: UsageTotals;
}

export interface PoolUserBreakdownItem {
  user_id: number | null;
  user_name: string;
  user_color: string;
  share: number;
  cost_share?: number;
  estimated_cost: number | null;
  usage: UsageTotals;
}

export interface PoolOverviewItem {
  id: number;
  name: string;
  plan_type: PoolPlanType;
  color: string;
  note: string | null;
  primary_account_id: number | null;
  primary_account_email: string | null;
  account_count: number;
  active_account_count: number;
  participant_count: number;
  active_participant_count: number;
  tier_mismatch_count: number;
  device_count: number;
  online_device_count: number;
  share: number;
  monthly_cost: number | null;
  cost_currency: CostCurrency;
  cost_split_mode: CostSplitMode;
  tokens_5h: number;
  tokens_week: number;
  tokens_month: number;
  quota_5h: QuotaStatus | null;
  quota_weekly: QuotaStatus | null;
  quota_monthly: QuotaStatus | null;
  live_quota: LiveQuotaSnapshot | null;
  weekly_quota?: WeeklyQuotaBreakdown | null;
  accounts: PoolAccountItem[];
  user_breakdown: PoolUserBreakdownItem[];
  usage: UsageTotals;
}

export interface UnassignedPoolSummary {
  account_count: number;
  share: number;
  tokens_5h: number;
  tokens_week: number;
  tokens_month: number;
  accounts: PoolAccountItem[];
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
  user_id: number | null;
  user_name: string;
  user_color: string;
  member_id: number | null;
  member_name: string;
  member_color: string;
  custom_label: string | null;
  label: string | null;
  display_name: string;
  hostname: string;
  platform: string;
  os_version: string;
  arch: string;
  client_kind: string;
  client_version: string;
  member_display_name: string | null;
  observed_account_id: number | null;
  observed_account_email: string | null;
  manual_account_id: number | null;
  is_manual_account: boolean;
  effective_account_id: number | null;
  account_email: string | null;
  account_name: string | null;
  account_role: AccountRole;
  account_source: 'live' | 'cached' | 'none';
  account_observed_at: string | null;
  pool_id: number | null;
  pool_name: string | null;
  pool_color: string | null;
  pool_plan_type: PoolPlanType | null;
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
    cycle_start?: string | null;
    cycle_reset_at?: string | null;
    cycle_source?: 'live_quota' | 'calendar_week' | null;
    has_multiple_cycles?: boolean;
  };
  source: SourceFilter;
  group: {
    name: string;
    monthly_plan_cost: number | null;
    allocated_plan_cost?: number | null;
    costs_by_currency?: Record<string, CurrencyCostSummary>;
    global_monthly_plan_cost: number | null;
    cost_currency: CostCurrency;
    cost_split_mode: CostSplitMode;
    cost_source: 'pools' | 'mixed_currency' | 'global' | 'none';
    daily_member_token_limit: number | null;
    monthly_member_token_limit: number | null;
    group_monthly_token_limit: number | null;
    group_monthly_quota: QuotaStatus | null;
    online_threshold_minutes: number;
  };
  fleet: {
    user_count: number;
    active_user_count: number;
    member_count: number;
    active_member_count: number;
    pool_count: number;
    account_count: number;
    device_count: number;
    online_device_count: number;
    unassigned_device_count: number;
    unassigned_account_count: number;
    tier_mismatch_count?: number;
  };
  overall: UsageTotals;
  series: UsageSeries;
  users: UserOverviewItem[];
  members: UserOverviewItem[];
  unassigned_devices: UnassignedDevicesSummary | null;
  pools: PoolOverviewItem[];
  unassigned_pool: UnassignedPoolSummary | null;
  models: ModelBreakdownItem[];
  sources: SourceBreakdownItem[];
  devices: DeviceItem[];
}

export interface UserDetailResponse {
  user: {
    id: number;
    name: string;
    color: string;
    note: string | null;
    is_hidden: boolean;
    account_count: number;
    subscribed_pool_count: number;
    estimated_costs_by_currency: Record<string, number>;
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
    cycle_start?: string | null;
    cycle_reset_at?: string | null;
    cycle_source?: 'live_quota' | 'calendar_week' | null;
    has_multiple_cycles?: boolean;
  };
  source: SourceFilter;
  overall: UsageTotals;
  series: UsageSeries;
  pools: UserPoolBadge[];
  accounts: {
    account_id: number;
    email: string | null;
    display_name: string;
    role: AccountRole;
    detected_tier_name?: string | null;
    pool_id: number | null;
    pool_name: string | null;
    share: number;
    usage: UsageTotals;
  }[];
  devices: DeviceItem[];
  models: ModelBreakdownItem[];
  sources: SourceBreakdownItem[];
}

export interface ViewerGuardRuleItem {
  id: number;
  name: string;
  scope_type: QuotaRuleScopeType;
  scope_label: string;
  window_kind: QuotaRuleWindowKind;
  window_label: string;
  metric: QuotaRuleMetric;
  action: QuotaRuleAction;
  used: number;
  limit: number;
  ratio: number;
  status: QuotaLevel;
  reset_at: string;
}

export interface ViewerGuardSummary {
  guard_enabled: boolean;
  status: GuardDecision;
  highest_ratio: number;
  scope_note: string;
  rules: ViewerGuardRuleItem[];
}

export interface PoolDetailResponse {
  pool: {
    id: number;
    name: string;
    plan_type: PoolPlanType;
    color: string;
    note: string | null;
    is_hidden: boolean;
    primary_account_id: number | null;
    primary_account_email: string | null;
    participant_count: number;
    active_participant_count: number;
    tier_mismatch_count: number;
    monthly_cost: number | null;
    cost_currency: CostCurrency;
    cost_split_mode: CostSplitMode;
    window_5h_token_limit: number | null;
    weekly_token_limit: number | null;
    monthly_token_limit: number | null;
    tokens_5h: number;
    tokens_week: number;
    tokens_month: number;
    quota_5h: QuotaStatus | null;
    quota_weekly: QuotaStatus | null;
    quota_monthly: QuotaStatus | null;
    live_quota: LiveQuotaSnapshot | null;
    weekly_quota?: WeeklyQuotaBreakdown | null;
  };
  range: {
    key: RangeKey;
    from: string;
    to: string;
    chart_unit: 'hour' | 'day' | 'week';
    cycle_start?: string | null;
    cycle_reset_at?: string | null;
    cycle_source?: 'live_quota' | 'calendar_week' | null;
    has_multiple_cycles?: boolean;
  };
  source: SourceFilter;
  overall: UsageTotals;
  series: UsageSeries;
  accounts: PoolAccountItem[];
  user_breakdown: PoolUserBreakdownItem[];
  devices: DeviceItem[];
  models: ModelBreakdownItem[];
  sources: SourceBreakdownItem[];
}

export interface ViewerSubscriptionParticipant {
  user_id: number | null;
  user_name: string;
  user_color: string;
  is_self: boolean;
  share: number;
  cost_share: number;
  estimated_cost: number | null;
  usage: UsageTotals;
}

export interface ViewerSubscriptionItem {
  pool_id: number;
  pool_name: string;
  pool_color: string;
  plan_type: PoolPlanType;
  note: string | null;
  participant_count: number;
  active_participant_count: number;
  monthly_cost: number | null;
  cost_currency: CostCurrency;
  cost_split_mode: CostSplitMode;
  pool_total_tokens: number;
  pool_usage: UsageTotals;
  tokens_5h: number;
  tokens_week: number;
  tokens_month: number;
  quota_5h: QuotaStatus | null;
  quota_weekly: QuotaStatus | null;
  quota_monthly: QuotaStatus | null;
  live_quota: LiveQuotaSnapshot | null;
  weekly_quota?: WeeklyQuotaBreakdown | null;
  my_usage: UsageTotals;
  my_share: number;
  my_cost_share: number;
  my_estimated_cost: number | null;
  participants: ViewerSubscriptionParticipant[];
}

export interface ViewerPersonalDashboardResponse {
  generated_at: string;
  timezone: string;
  group_name: string;
  range: {
    key: RangeKey;
    from: string;
    to: string;
    chart_unit: 'hour' | 'day' | 'week';
    cycle_start?: string | null;
    cycle_reset_at?: string | null;
    cycle_source?: 'live_quota' | 'calendar_week' | null;
    has_multiple_cycles?: boolean;
  };
  source: SourceFilter;
  user: {
    id: number;
    name: string;
    color: string;
    subscribed_pool_count: number;
    device_count: number;
    online_device_count: number;
    estimated_costs_by_currency: Record<string, number>;
    daily_quota: QuotaStatus | null;
    monthly_quota: QuotaStatus | null;
  };
  overall: UsageTotals;
  series: UsageSeries;
  subscriptions: ViewerSubscriptionItem[];
  unassigned_usage: UsageTotals | null;
  devices: DeviceItem[];
  models: ModelBreakdownItem[];
  sources: SourceBreakdownItem[];
  guard_summary?: ViewerGuardSummary;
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
  guard_enabled: boolean;
  guard_policy_ttl_seconds: number;
  guard_fast_sync_ratio: number;
  guard_fast_sync_interval_seconds: number;
  guard_fail_mode: GuardFailMode;
  group_ingest_token: string;
  group_ingest_token_preview: string;
  updated_at: string;
}

export interface AdminUserItem {
  id: number;
  name: string;
  color: string;
  daily_token_limit: number | null;
  monthly_token_limit: number | null;
  is_hidden: boolean;
  note: string | null;
  device_count: number;
  online_device_count: number;
  created_at: string;
  updated_at: string;
}

export interface AdminPoolItem {
  id: number;
  name: string;
  plan_type: PoolPlanType;
  primary_account_id: number | null;
  primary_account_email: string | null;
  color: string;
  monthly_cost: number | null;
  cost_currency: CostCurrency;
  cost_split_mode: CostSplitMode;
  window_5h_token_limit: number | null;
  weekly_token_limit: number | null;
  monthly_token_limit: number | null;
  is_hidden: boolean;
  note: string | null;
  account_count: number;
  tier_mismatch_count?: number;
  created_at: string;
  updated_at: string;
}

export interface AdminAccountItem {
  id: number;
  email: string;
  account_name: string | null;
  label: string | null;
  display_name: string;
  role: AccountRole;
  pool_id: number | null;
  pool_name: string | null;
  pool_color: string | null;
  pool_plan_type?: PoolPlanType | null;
  default_user_id: number | null;
  default_user_name: string | null;
  detected_tier_id: string | null;
  detected_tier_name: string | null;
  inferred_plan_type?: PoolPlanType | null;
  tier_mismatch?: boolean;
  live_quota: LiveQuotaSnapshot | null;
  device_count: number;
  first_seen_at: string;
  last_seen_at: string;
}

export interface AdminDeviceItem {
  device_id: string;
  user_id: number | null;
  user_name: string | null;
  user_color: string | null;
  custom_label: string | null;
  label: string | null;
  display_name: string;
  hostname: string;
  platform: string;
  os_version: string;
  arch: string;
  client_kind: string;
  client_version: string;
  member_display_name: string | null;
  observed_account_id: number | null;
  observed_account_email: string | null;
  manual_account_id: number | null;
  effective_account_id: number | null;
  account_email: string | null;
  account_role: AccountRole;
  account_source: string;
  detected_tier_name?: string | null;
  pool_id: number | null;
  pool_name: string | null;
  pool_plan_type?: PoolPlanType | null;
  tier_mismatch?: boolean;
  distinct_account_count?: number;
  unassigned_account_tokens: number;
  last_received_at: string;
  last_trigger: string;
  is_online: boolean;
  guard_status?: GuardDecision | null;
  guard_highest_ratio?: number | null;
  guard_matched_rule_name?: string | null;
  last_policy_issued_at?: string | null;
}

export interface QuotaRuleItem {
  id: number;
  name: string;
  scope_type: QuotaRuleScopeType;
  scope_label: string;
  target_label: string;
  device_id: string | null;
  user_id: number | null;
  account_id: number | null;
  pool_id: number | null;
  window_kind: QuotaRuleWindowKind;
  window_label: string;
  metric: QuotaRuleMetric;
  metric_label: string;
  limit: number;
  warn_ratio: number;
  action: QuotaRuleAction;
  enabled: boolean;
  note: string | null;
  used: number;
  ratio: number;
  status: QuotaLevel;
  reset_at: string;
  created_at: string;
  updated_at: string;
}

export interface PushTokenItem {
  id: number;
  name: string;
  token_prefix: string;
  bound_user_id: number | null;
  bound_user_name: string | null;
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
  user_id: number | null;
  account_id: number | null;
  trigger: string;
  sent_at: string;
  received_at: string;
  status: string;
  token_label: string;
  device_name: string;
  user_name: string | null;
  account_email: string | null;
}

export type AdminTab = 'devices' | 'pools' | 'accounts' | 'users' | 'guard' | 'settings';
