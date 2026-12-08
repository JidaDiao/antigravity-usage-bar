import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  Activity,
  AtSign,
  Check,
  Copy,
  Eye,
  EyeOff,
  GitMerge,
  Layers,
  Lock,
  Pencil,
  Plus,
  RefreshCw,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Users,
  X,
} from 'lucide-react';
import { api, ApiError } from '../lib/api';
import { copyToClipboard } from '../lib/clipboard';
import type {
  AccountRole,
  AdminAccountItem,
  AdminDeviceItem,
  AdminPoolItem,
  AdminSettings,
  AdminTab,
  AdminTokensResponse,
  AdminUserItem,
  CostCurrency,
  CostSplitMode,
  GuardFailMode,
  HistoryReattribMode,
  IngestEventItem,
  PoolPlanType,
  QuotaRuleAction,
  QuotaRuleItem,
  QuotaRuleMetric,
  QuotaRuleScopeType,
  QuotaRuleWindowKind,
  Role,
} from '../types/api';
import {
  MEMBER_COLOR_TOKENS,
  formatTokens,
  memberColorVar,
  planTypeLabel,
  relativeTime,
} from '../lib/format';
import { parseTokenLimitInput } from '../lib/quota';
import { OverlayShell } from './ui/OverlayShell';

interface AdminDrawerProps {
  open: boolean;
  initialTab?: AdminTab;
  role: Role;
  onClose: () => void;
  onElevated: () => void;
  onDataChanged: () => void;
}

export function AdminDrawer({
  open,
  initialTab = 'devices',
  role,
  onClose,
  onElevated,
  onDataChanged,
}: AdminDrawerProps) {
  const [tab, setTab] = useState<AdminTab>(initialTab);
  const [adminPassword, setAdminPassword] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);
  const [authLoading, setAuthLoading] = useState(false);

  const [settings, setSettings] = useState<AdminSettings | null>(null);
  const [users, setUsers] = useState<AdminUserItem[]>([]);
  const [pools, setPools] = useState<AdminPoolItem[]>([]);
  const [accounts, setAccounts] = useState<AdminAccountItem[]>([]);
  const [devices, setDevices] = useState<AdminDeviceItem[]>([]);
  const [tokensData, setTokensData] = useState<AdminTokensResponse | null>(null);
  const [events, setEvents] = useState<IngestEventItem[]>([]);
  const [quotaRules, setQuotaRules] = useState<QuotaRuleItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  // Device filter & history mode
  const [onlyUnassignedDevices, setOnlyUnassignedDevices] = useState(false);
  const [deviceHistoryModes, setDeviceHistoryModes] = useState<Record<string, HistoryReattribMode>>({});

  // Create User form
  const [newUserName, setNewUserName] = useState('');
  const [newUserColor, setNewUserColor] = useState('indigo');
  const [editingUserId, setEditingUserId] = useState<number | null>(null);
  const [editUserName, setEditUserName] = useState('');
  const [editUserColor, setEditUserColor] = useState('indigo');
  const [editUserDaily, setEditUserDaily] = useState('');
  const [editUserMonthly, setEditUserMonthly] = useState('');
  const [mergeSourceId, setMergeSourceId] = useState('');
  const [mergeTargetId, setMergeTargetId] = useState('');

  // Create & Edit Pool form
  const [newPoolName, setNewPoolName] = useState('');
  const [newPoolPlan, setNewPoolPlan] = useState<PoolPlanType>('ultra_20x');
  const [newPoolPrimaryAcc, setNewPoolPrimaryAcc] = useState('');
  const [newPoolCost, setNewPoolCost] = useState('');
  const [newPoolCurrency, setNewPoolCurrency] = useState<CostCurrency>('USD');
  const [newPool5hLimit, setNewPool5hLimit] = useState('');
  const [newPoolWeekLimit, setNewPoolWeekLimit] = useState('');
  const [editingPoolId, setEditingPoolId] = useState<number | null>(null);
  const [editPoolName, setEditPoolName] = useState('');
  const [editPoolPlan, setEditPoolPlan] = useState<PoolPlanType>('ultra_20x');
  const [editPoolColor, setEditPoolColor] = useState('indigo');
  const [editPoolPrimaryAcc, setEditPoolPrimaryAcc] = useState('');
  const [editPoolCost, setEditPoolCost] = useState('');
  const [editPoolCurrency, setEditPoolCurrency] = useState<CostCurrency>('USD');
  const [editPoolSplit, setEditPoolSplit] = useState<CostSplitMode>('total_tokens');
  const [editPool5hLimit, setEditPool5hLimit] = useState('');
  const [editPoolWeekLimit, setEditPoolWeekLimit] = useState('');
  const [editPoolMonthLimit, setEditPoolMonthLimit] = useState('');

  // Create Account form
  const [newAccEmail, setNewAccEmail] = useState('');
  const [newAccLabel, setNewAccLabel] = useState('');
  const [newAccRole, setNewAccRole] = useState<AccountRole>('family_member');
  const [newAccPoolId, setNewAccPoolId] = useState('');
  const [newAccDefaultUserId, setNewAccDefaultUserId] = useState('');
  const [onlyUnassignedAccounts, setOnlyUnassignedAccounts] = useState(false);

  // Settings form drafts
  const [groupName, setGroupName] = useState('');
  const [monthlyCost, setMonthlyCost] = useState('');
  const [costCurrency, setCostCurrency] = useState<CostCurrency>('USD');
  const [costSplitMode, setCostSplitMode] = useState<CostSplitMode>('total_tokens');
  const [dailyLimit, setDailyLimit] = useState('');
  const [monthlyLimit, setMonthlyLimit] = useState('');
  const [groupMonthlyLimit, setGroupMonthlyLimit] = useState('');
  const [onlineMinutes, setOnlineMinutes] = useState('15');
  const [exposeGroupToken, setExposeGroupToken] = useState(true);
  const [newViewerPw, setNewViewerPw] = useState('');
  const [newAdminPw, setNewAdminPw] = useState('');

  // Guard global & rule drafts
  const [guardEnabled, setGuardEnabled] = useState(false);
  const [guardFailMode, setGuardFailMode] = useState<GuardFailMode>('open');
  const [guardTtlSeconds, setGuardTtlSeconds] = useState('600');
  const [guardFastSyncPct, setGuardFastSyncPct] = useState('85');
  const [guardFastSyncPctInitial, setGuardFastSyncPctInitial] = useState('85');
  const [guardFastSyncInterval, setGuardFastSyncInterval] = useState('60');

  const [newRuleName, setNewRuleName] = useState('');
  const [newRuleScope, setNewRuleScope] = useState<QuotaRuleScopeType>('device');
  const [newRuleDeviceId, setNewRuleDeviceId] = useState('');
  const [newRuleUserId, setNewRuleUserId] = useState('');
  const [newRuleAccountId, setNewRuleAccountId] = useState('');
  const [newRulePoolId, setNewRulePoolId] = useState('');
  const [newRuleWindow, setNewRuleWindow] = useState<QuotaRuleWindowKind>('week');
  const [newRuleMetric, setNewRuleMetric] = useState<QuotaRuleMetric>('total_tokens');
  const [newRuleLimitText, setNewRuleLimitText] = useState('50M');
  const [newRuleWarnPct, setNewRuleWarnPct] = useState('80');
  const [newRuleAction, setNewRuleAction] = useState<QuotaRuleAction>('warn');

  const [editingRuleId, setEditingRuleId] = useState<number | null>(null);
  const [editRuleName, setEditRuleName] = useState('');
  const [editRuleWindow, setEditRuleWindow] = useState<QuotaRuleWindowKind>('week');
  const [editRuleMetric, setEditRuleMetric] = useState<QuotaRuleMetric>('total_tokens');
  const [editRuleLimitText, setEditRuleLimitText] = useState('');
  const [editRuleWarnPct, setEditRuleWarnPct] = useState('80');
  const [editRuleAction, setEditRuleAction] = useState<QuotaRuleAction>('warn');
  const [editRuleEnabled, setEditRuleEnabled] = useState(true);

  // Token drafts
  const [newTokenName, setNewTokenName] = useState('');
  const [newTokenUserId, setNewTokenUserId] = useState('');
  const [freshToken, setFreshToken] = useState<{
    name: string;
    token: string;
    import_uri: string;
    linux_import_command: string;
  } | null>(null);
  const [revealGroupTok, setRevealGroupTok] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const requestSeqRef = useRef(0);
  const flashTimerRef = useRef<number | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (open) {
      setTab(initialTab);
    } else {
      requestSeqRef.current += 1;
      // Clear sensitive plaintext secrets and transient UI states when the drawer closes.
      setFreshToken(null);
      setRevealGroupTok(false);
      setEditingUserId(null);
      setEditingPoolId(null);
      setEditingRuleId(null);
      setNewRuleName('');
      setNewRuleDeviceId('');
      setNewRuleUserId('');
      setNewRuleAccountId('');
      setNewRulePoolId('');
      setAdminPassword('');
      setAuthError(null);
      setOnlyUnassignedDevices(false);
      setOnlyUnassignedAccounts(false);
    }
  }, [open, initialTab]);

  const parseOptionalNonNegInt = (raw: string, fieldLabel: string): number | null | 'invalid' => {
    const trimmed = raw.trim();
    if (trimmed === '') return null;
    const parsed = Number(trimmed);
    if (!Number.isFinite(parsed) || !Number.isInteger(parsed) || parsed < 0) {
      flash('err', `${fieldLabel}必须是非负整数`);
      return 'invalid';
    }
    return parsed;
  };

  const parseOptionalNonNegNumber = (raw: string, fieldLabel: string): number | null | 'invalid' => {
    const trimmed = raw.trim();
    if (trimmed === '') return null;
    const parsed = Number(trimmed);
    if (!Number.isFinite(parsed) || parsed < 0) {
      flash('err', `${fieldLabel}必须是非负数字`);
      return 'invalid';
    }
    return parsed;
  };

  const flash = useCallback((kind: 'ok' | 'err', text: string) => {
    setNotice({ kind, text });
    if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => {
      flashTimerRef.current = null;
      setNotice((curr) => (curr?.text === text ? null : curr));
    }, 3500);
  }, []);

  const copyText = async (key: string, text: string) => {
    if (await copyToClipboard(text)) {
      setCopiedKey(key);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => {
        copyTimerRef.current = null;
        setCopiedKey((k) => (k === key ? null : k));
      }, 1800);
    }
  };

  const loadAllAdminData = useCallback(async () => {
    const seq = ++requestSeqRef.current;
    setLoading(true);
    try {
      const [s, u, p, a, d, t, e, qr] = await Promise.all([
        api.getAdminSettings(),
        api.getAdminUsers(),
        api.getAdminPools(),
        api.getAdminAccounts(),
        api.getAdminDevices(),
        api.getAdminTokens(),
        api.getAdminEvents(40),
        api.getAdminQuotaRules(),
      ]);
      if (seq !== requestSeqRef.current) return;
      setSettings(s);
      setGroupName(s.group_name);
      setMonthlyCost(s.monthly_plan_cost !== null ? String(s.monthly_plan_cost) : '');
      setCostCurrency(s.cost_currency);
      setCostSplitMode(s.cost_split_mode);
      setDailyLimit(s.daily_member_token_limit !== null ? String(s.daily_member_token_limit) : '');
      setMonthlyLimit(s.monthly_member_token_limit !== null ? String(s.monthly_member_token_limit) : '');
      setGroupMonthlyLimit(s.group_monthly_token_limit !== null ? String(s.group_monthly_token_limit) : '');
      setOnlineMinutes(String(s.online_threshold_minutes));
      setExposeGroupToken(s.expose_group_token_to_viewers);
      setGuardEnabled(s.guard_enabled);
      setGuardFailMode(s.guard_fail_mode);
      setGuardTtlSeconds(String(s.guard_policy_ttl_seconds));
      const fastPctStr = String(Math.round((s.guard_fast_sync_ratio ?? 0.85) * 100));
      setGuardFastSyncPct(fastPctStr);
      setGuardFastSyncPctInitial(fastPctStr);
      setGuardFastSyncInterval(String(s.guard_fast_sync_interval_seconds));
      setUsers(u.users);
      setPools(p.pools);
      setAccounts(a.accounts);
      setDevices(d.devices);
      setTokensData(t);
      setEvents(e.events);
      setQuotaRules(qr.rules);
    } catch (err) {
      if (seq !== requestSeqRef.current) return;
      flash('err', err instanceof ApiError ? err.message : '加载管理数据失败');
    } finally {
      if (seq === requestSeqRef.current) setLoading(false);
    }
  }, [flash]);

  useEffect(() => {
    if (open && role === 'admin') {
      loadAllAdminData();
    }
  }, [open, role, loadAllAdminData]);


  const isUnassignedAccount = (a: AdminAccountItem) => a.pool_id === null && a.role !== 'standalone';
  const unassignedDeviceCount = devices.filter((d) => d.user_id === null).length;
  const unassignedAccountCount = accounts.filter(isUnassignedAccount).length;

  useEffect(() => {
    if (onlyUnassignedDevices && unassignedDeviceCount === 0) {
      setOnlyUnassignedDevices(false);
    }
  }, [onlyUnassignedDevices, unassignedDeviceCount]);

  useEffect(() => {
    if (onlyUnassignedAccounts && unassignedAccountCount === 0) {
      setOnlyUnassignedAccounts(false);
    }
  }, [onlyUnassignedAccounts, unassignedAccountCount]);


  const handleElevate = async (e: FormEvent) => {
    e.preventDefault();
    if (!adminPassword) return;
    setAuthLoading(true);
    setAuthError(null);
    try {
      await api.login(adminPassword, true);
      setAdminPassword('');
      onElevated();
    } catch (err) {
      setAuthError(err instanceof ApiError ? err.message : '管理员验证失败');
    } finally {
      setAuthLoading(false);
    }
  };

  // --- Device handlers ---
  const handleUpdateDeviceUser = async (deviceId: string, rawVal: string) => {
    try {
      const payload = rawVal === '' ? { clear_user: true } : { user_id: Number(rawVal) };
      await api.updateAdminDevice(deviceId, payload);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', rawVal === '' ? '已解除设备使用人绑定' : '已更新设备归属使用人');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '更新设备归属失败');
    }
  };

  const handleUpdateDeviceAccount = async (dev: AdminDeviceItem, rawVal: string) => {
    const mode: HistoryReattribMode = deviceHistoryModes[dev.device_id] ?? 'future_only';
    if (mode === 'reassign_all') {
      if (rawVal === '' && !dev.observed_account_id) {
        flash('err', '该设备尚无自动观测账号，无法执行全量历史重归');
        return;
      }
      if (
        !window.confirm(
          `确认将设备「${dev.display_name}」的全部历史用量统一重归到新选定账号？此操作将覆盖该设备此前的多账号分账记录。`
        )
      ) {
        return;
      }
    }
    try {
      const payload =
        rawVal === ''
          ? { clear_manual_account: true, history_mode: mode }
          : { manual_account_id: Number(rawVal), history_mode: mode };
      const res = await api.updateAdminDevice(dev.device_id, payload);
      await loadAllAdminData();
      onDataChanged();
      flash(
        'ok',
        res.reattributed_rows > 0
          ? `已更新设备账号归属，并同步处理了 ${res.reattributed_rows} 条历史分账`
          : '已更新设备账号归属'
      );
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '更新设备账号失败');
    }
  };

  const handleApplyDeviceHistoryMode = async (dev: AdminDeviceItem) => {
    const mode: HistoryReattribMode = deviceHistoryModes[dev.device_id] ?? 'future_only';
    if (mode === 'future_only') return;
    if (!dev.effective_account_id) {
      flash('err', '请先为该设备观测或指定一个账号');
      return;
    }
    if (
      mode === 'reassign_all' &&
      !window.confirm(
        `确认将设备「${dev.display_name}」的全部历史用量统一重归到当前生效账号（${dev.account_email ?? ''}）？此操作不可撤销。`
      )
    ) {
      return;
    }
    try {
      const res = await api.updateAdminDevice(dev.device_id, {
        history_mode: mode,
        apply_history_mode: true,
      });
      await loadAllAdminData();
      onDataChanged();
      flash(
        'ok',
        mode === 'reassign_all'
          ? `已将该设备 ${res.reattributed_rows} 条全部历史重归到当前账号`
          : `已将该设备 ${res.reattributed_rows} 条未识别历史补归到当前账号`
      );
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '执行历史重归失败');
    }
  };

  const handleBackfillDeviceUnassigned = async (dev: AdminDeviceItem) => {
    if (!dev.effective_account_id) {
      flash('err', '请先为该设备观测或指定一个账号');
      return;
    }
    try {
      const res = await api.updateAdminDevice(dev.device_id, {
        history_mode: 'backfill_unassigned',
        apply_history_mode: true,
      });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已将该设备 ${res.reattributed_rows} 条未识别历史补归到当前账号`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '补归失败');
    }
  };

  const handleDeleteDevice = async (dev: AdminDeviceItem) => {
    if (!window.confirm(`确认删除设备「${dev.display_name}」及其历史用量数据？此操作不可撤销。`)) {
      return;
    }
    try {
      await api.deleteAdminDevice(dev.device_id);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已删除设备 ${dev.display_name}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '删除设备失败');
    }
  };

  // --- Pool handlers ---
  const handleCreatePool = async (e: FormEvent) => {
    e.preventDefault();
    if (!newPoolName.trim()) return;
    const payload: Record<string, unknown> = {
      name: newPoolName.trim(),
      plan_type: newPoolPlan,
      cost_currency: newPoolCurrency,
    };
    if (newPoolPrimaryAcc) payload.primary_account_id = Number(newPoolPrimaryAcc);
    const parsedCost = parseOptionalNonNegNumber(newPoolCost, '本池月费');
    if (parsedCost === 'invalid') return;
    if (parsedCost !== null) payload.monthly_cost = parsedCost;
    const parsed5h = parseOptionalNonNegInt(newPool5hLimit, '5h 警戒线');
    if (parsed5h === 'invalid') return;
    if (parsed5h !== null) payload.window_5h_token_limit = parsed5h;
    const parsedWeek = parseOptionalNonNegInt(newPoolWeekLimit, '周警戒线');
    if (parsedWeek === 'invalid') return;
    if (parsedWeek !== null) payload.weekly_token_limit = parsedWeek;

    try {
      await api.createAdminPool(payload);
      setNewPoolName('');
      setNewPoolPrimaryAcc('');
      setNewPoolCost('');
      setNewPool5hLimit('');
      setNewPoolWeekLimit('');
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '已创建主账号订阅池');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '创建订阅池失败');
    }
  };

  const startEditPool = (p: AdminPoolItem) => {
    setEditingPoolId(p.id);
    setEditPoolName(p.name);
    setEditPoolPlan(p.plan_type);
    setEditPoolColor(p.color);
    setEditPoolPrimaryAcc(p.primary_account_id !== null ? String(p.primary_account_id) : '');
    setEditPoolCost(p.monthly_cost !== null ? String(p.monthly_cost) : '');
    setEditPoolCurrency(p.cost_currency);
    setEditPoolSplit(p.cost_split_mode);
    setEditPool5hLimit(p.window_5h_token_limit !== null ? String(p.window_5h_token_limit) : '');
    setEditPoolWeekLimit(p.weekly_token_limit !== null ? String(p.weekly_token_limit) : '');
    setEditPoolMonthLimit(p.monthly_token_limit !== null ? String(p.monthly_token_limit) : '');
  };

  const handleSavePool = async (poolId: number) => {
    if (!editPoolName.trim()) {
      flash('err', '订阅池名称不能为空');
      return;
    }
    const payload: Record<string, unknown> = {
      name: editPoolName.trim(),
      plan_type: editPoolPlan,
      color: editPoolColor,
      cost_currency: editPoolCurrency,
      cost_split_mode: editPoolSplit,
    };
    if (editPoolPrimaryAcc === '') payload.clear_primary_account = true;
    else payload.primary_account_id = Number(editPoolPrimaryAcc);

    const parsedCost = parseOptionalNonNegNumber(editPoolCost, '月费');
    if (parsedCost === 'invalid') return;
    if (parsedCost === null) payload.clear_monthly_cost = true;
    else payload.monthly_cost = parsedCost;

    const parsed5h = parseOptionalNonNegInt(editPool5hLimit, '5h 警戒线');
    if (parsed5h === 'invalid') return;
    if (parsed5h === null) payload.clear_window_5h_token_limit = true;
    else payload.window_5h_token_limit = parsed5h;

    const parsedWeek = parseOptionalNonNegInt(editPoolWeekLimit, '周警戒线');
    if (parsedWeek === 'invalid') return;
    if (parsedWeek === null) payload.clear_weekly_token_limit = true;
    else payload.weekly_token_limit = parsedWeek;

    const parsedMonth = parseOptionalNonNegInt(editPoolMonthLimit, '月警戒线');
    if (parsedMonth === 'invalid') return;
    if (parsedMonth === null) payload.clear_monthly_token_limit = true;
    else payload.monthly_token_limit = parsedMonth;

    try {
      await api.updateAdminPool(poolId, payload);
      setEditingPoolId(null);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '订阅池配置已更新');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '更新订阅池失败');
    }
  };

  const toggleHidePool = async (p: AdminPoolItem) => {
    try {
      await api.updateAdminPool(p.id, { is_hidden: !p.is_hidden });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', p.is_hidden ? `已恢复显示订阅池 ${p.name}` : `已隐藏订阅池 ${p.name}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '操作失败');
    }
  };

  const handleDeletePool = async (p: AdminPoolItem) => {
    if (!window.confirm(`确认删除主账号池「${p.name}」？池内账号将恢复为「待归池」，历史 Token 数据不会丢失。`)) {
      return;
    }
    try {
      await api.deleteAdminPool(p.id);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已删除订阅池 ${p.name}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '删除订阅池失败');
    }
  };

  // --- Account handlers ---
  const handleCreateAccount = async (e: FormEvent) => {
    e.preventDefault();
    if (!newAccEmail.trim()) return;
    const payload: Record<string, unknown> = {
      email: newAccEmail.trim(),
      role: newAccRole,
    };
    if (newAccLabel.trim()) payload.label = newAccLabel.trim();
    if (newAccPoolId) payload.pool_id = Number(newAccPoolId);
    if (newAccDefaultUserId) payload.default_user_id = Number(newAccDefaultUserId);
    try {
      await api.createAdminAccount(payload);
      setNewAccEmail('');
      setNewAccLabel('');
      setNewAccPoolId('');
      setNewAccDefaultUserId('');
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '已预录 Google 账号');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '新增账号失败');
    }
  };

  const handleQuickUpdateAccount = async (
    accountId: number,
    patch: Record<string, unknown>,
    okMsg: string
  ) => {
    try {
      const res = await api.updateAdminAccount(accountId, patch);
      await loadAllAdminData();
      onDataChanged();
      const claimed = res.auto_claimed_devices ?? 0;
      flash('ok', claimed > 0 ? `${okMsg}，并自动认领了 ${claimed} 台待分配设备` : okMsg);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '更新账号失败');
    }
  };

  const handleQuickCreatePoolForAccount = async (acc: AdminAccountItem) => {
    const inferredPlan: PoolPlanType = acc.inferred_plan_type ?? 'ultra';
    const baseName = acc.label || acc.account_name || acc.email.split('@')[0] || acc.email;
    const poolName = `${planTypeLabel(inferredPlan)} · ${baseName}`.slice(0, 80);
    try {
      await api.createAdminPool({
        name: poolName,
        plan_type: inferredPlan,
        primary_account_id: acc.id,
        cost_currency: 'USD',
      });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已为 ${acc.email} 创建独立订阅池「${poolName}」`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '一键建池失败');
    }
  };

  const handleDeleteAccount = async (acc: AdminAccountItem) => {
    if (!window.confirm(`确认删除账号「${acc.email}」？其历史分账将归入「未观测账号」以保持总量守恒。`)) {
      return;
    }
    try {
      await api.deleteAdminAccount(acc.id);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已删除账号 ${acc.email}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '删除账号失败');
    }
  };

  // --- User handlers ---
  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    if (!newUserName.trim()) return;
    try {
      await api.createAdminUser({ name: newUserName.trim(), color: newUserColor });
      setNewUserName('');
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '已新建使用人');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '新建使用人失败');
    }
  };

  const startEditUser = (u: AdminUserItem) => {
    setEditingUserId(u.id);
    setEditUserName(u.name);
    setEditUserColor(u.color);
    setEditUserDaily(u.daily_token_limit !== null ? String(u.daily_token_limit) : '');
    setEditUserMonthly(u.monthly_token_limit !== null ? String(u.monthly_token_limit) : '');
  };

  const saveEditUser = async (userId: number) => {
    if (!editUserName.trim()) {
      flash('err', '使用人姓名不能为空');
      return;
    }
    const payload: Record<string, unknown> = {
      name: editUserName.trim(),
      color: editUserColor,
    };
    const parsedDaily = parseOptionalNonNegInt(editUserDaily, '个人日警戒');
    if (parsedDaily === 'invalid') return;
    if (parsedDaily === null) payload.clear_daily_token_limit = true;
    else payload.daily_token_limit = parsedDaily;

    const parsedMonthly = parseOptionalNonNegInt(editUserMonthly, '个人月警戒');
    if (parsedMonthly === 'invalid') return;
    if (parsedMonthly === null) payload.clear_monthly_token_limit = true;
    else payload.monthly_token_limit = parsedMonthly;

    try {
      await api.updateAdminUser(userId, payload);
      setEditingUserId(null);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '使用人信息已更新');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '更新使用人失败');
    }
  };

  const toggleHideUser = async (u: AdminUserItem) => {
    try {
      await api.updateAdminUser(u.id, { is_hidden: !u.is_hidden });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', u.is_hidden ? `已恢复显示 ${u.name}` : `已隐藏 ${u.name}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '操作失败');
    }
  };

  const handleDeleteUser = async (u: AdminUserItem) => {
    if (!window.confirm(`确认删除使用人「${u.name}」？名下设备将变为「待分配」状态，用量数据不会丢失。`)) {
      return;
    }
    try {
      await api.deleteAdminUser(u.id);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已删除使用人 ${u.name}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '删除失败');
    }
  };

  const handleMergeUsers = async () => {
    const src = Number(mergeSourceId);
    const dst = Number(mergeTargetId);
    if (!src || !dst || src === dst) {
      flash('err', '请选择两个不同的使用人进行合并');
      return;
    }
    try {
      await api.mergeAdminUsers(src, dst);
      setMergeSourceId('');
      setMergeTargetId('');
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '已完成使用人合并，名下设备已全部迁移');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '合并失败');
    }
  };

  // --- Guard Handlers ---
  const formatLimitDraft = (limit: number): string => {
    if (limit % 1_000_000_000 === 0) return `${limit / 1_000_000_000}B`;
    if (limit % 1_000_000 === 0) return `${limit / 1_000_000}M`;
    if (limit % 1_000 === 0) return `${limit / 1_000}K`;
    return String(limit);
  };

  const handleSaveGuardSettings = async (e: FormEvent) => {
    e.preventDefault();
    const ttl = Number(guardTtlSeconds);
    const ratioPct = Number(guardFastSyncPct);
    const interval = Number(guardFastSyncInterval);
    if (!Number.isInteger(ttl) || ttl < 60 || ttl > 86400) {
      flash('err', '缓存有效期需为 60 ~ 86400 秒');
      return;
    }
    if (!Number.isInteger(ratioPct) || ratioPct < 50 || ratioPct > 100) {
      flash('err', '加速同步水位需为 50 ~ 100 之间的整数百分比');
      return;
    }
    if (!Number.isInteger(interval) || interval < 15 || interval > 300) {
      flash('err', '临近提频间隔需为 15 ~ 300 秒');
      return;
    }
    const fastSyncRatio =
      guardFastSyncPct === guardFastSyncPctInitial && settings?.guard_fast_sync_ratio !== undefined
        ? settings.guard_fast_sync_ratio
        : Number((ratioPct / 100).toFixed(2));
    try {
      await api.updateAdminSettings({
        guard_enabled: guardEnabled,
        guard_fail_mode: guardFailMode,
        guard_policy_ttl_seconds: ttl,
        guard_fast_sync_ratio: fastSyncRatio,
        guard_fast_sync_interval_seconds: interval,
      });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '已保存本机拦截全局策略');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '保存本机拦截策略失败');
    }
  };

  const handleCreateQuotaRule = async (e: FormEvent) => {
    e.preventDefault();
    const name = newRuleName.trim();
    if (!name) {
      flash('err', '请填写规则名称');
      return;
    }
    const limitVal = parseTokenLimitInput(newRuleLimitText);
    if (limitVal === null) {
      flash('err', 'Token 上限格式无效或超出安全上限，可填数字或如 50M / 500K');
      return;
    }
    const warnPct = Number(newRuleWarnPct);
    if (!Number.isInteger(warnPct) || warnPct < 1 || warnPct > 100) {
      flash('err', '预警百分比需为 1 ~ 100 之间的整数');
      return;
    }

    const payload: Parameters<typeof api.createAdminQuotaRule>[0] = {
      name,
      scope_type: newRuleScope,
      window_kind: newRuleWindow,
      metric: newRuleMetric,
      limit_value: limitVal,
      warn_ratio: Number((warnPct / 100).toFixed(2)),
      action: newRuleAction,
      enabled: true,
    };

    if (newRuleScope === 'device') {
      if (!newRuleDeviceId) {
        flash('err', '请选择目标设备');
        return;
      }
      payload.device_id = newRuleDeviceId;
    } else if (newRuleScope === 'user') {
      if (!newRuleUserId) {
        flash('err', '请选择目标成员');
        return;
      }
      payload.user_id = Number(newRuleUserId);
    } else if (newRuleScope === 'account') {
      if (!newRuleAccountId) {
        flash('err', '请选择目标账号');
        return;
      }
      payload.account_id = Number(newRuleAccountId);
    } else if (newRuleScope === 'pool') {
      if (!newRulePoolId) {
        flash('err', '请选择目标订阅池');
        return;
      }
      payload.pool_id = Number(newRulePoolId);
    } else if (newRuleScope === 'user_pool') {
      if (!newRuleUserId || !newRulePoolId) {
        flash('err', '请同时选择成员与订阅池');
        return;
      }
      payload.user_id = Number(newRuleUserId);
      payload.pool_id = Number(newRulePoolId);
    }

    try {
      await api.createAdminQuotaRule(payload);
      setNewRuleName('');
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已创建预算规则「${name}」`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '创建预算规则失败');
    }
  };

  const startEditRule = (rule: QuotaRuleItem) => {
    setEditingRuleId(rule.id);
    setEditRuleName(rule.name);
    setEditRuleWindow(rule.window_kind);
    setEditRuleMetric(rule.metric);
    setEditRuleLimitText(formatLimitDraft(rule.limit));
    setEditRuleWarnPct(String(Math.round(rule.warn_ratio * 100)));
    setEditRuleAction(rule.action);
    setEditRuleEnabled(rule.enabled);
  };

  const handleSaveRule = async (e: FormEvent, ruleId: number) => {
    e.preventDefault();
    const name = editRuleName.trim();
    if (!name) {
      flash('err', '请填写规则名称');
      return;
    }
    const limitVal = parseTokenLimitInput(editRuleLimitText);
    if (limitVal === null) {
      flash('err', 'Token 上限格式无效或超出安全上限，可填数字或如 50M / 500K');
      return;
    }
    const warnPct = Number(editRuleWarnPct);
    if (!Number.isInteger(warnPct) || warnPct < 1 || warnPct > 100) {
      flash('err', '预警百分比需为 1 ~ 100 之间的整数');
      return;
    }
    try {
      await api.updateAdminQuotaRule(ruleId, {
        name,
        window_kind: editRuleWindow,
        metric: editRuleMetric,
        limit_value: limitVal,
        warn_ratio: Number((warnPct / 100).toFixed(2)),
        action: editRuleAction,
        enabled: editRuleEnabled,
      });
      setEditingRuleId(null);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已更新规则「${name}」`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '更新规则失败');
    }
  };

  const handleToggleRuleAction = async (rule: QuotaRuleItem) => {
    const nextAction: QuotaRuleAction = rule.action === 'block' ? 'warn' : 'block';
    try {
      await api.updateAdminQuotaRule(rule.id, { action: nextAction });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', nextAction === 'block' ? `已将「${rule.name}」设为本机拦截` : `已将「${rule.name}」降级为仅预警`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '切换动作失败');
    }
  };

  const handleToggleRuleEnabled = async (rule: QuotaRuleItem) => {
    try {
      await api.updateAdminQuotaRule(rule.id, { enabled: !rule.enabled });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', !rule.enabled ? `已启用「${rule.name}」` : `已停用「${rule.name}」`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '切换状态失败');
    }
  };

  const handleDeleteQuotaRule = async (rule: QuotaRuleItem) => {
    if (!window.confirm(`确定删除预算规则「${rule.name}」吗？此操作不可撤销。`)) {
      return;
    }
    try {
      await api.deleteAdminQuotaRule(rule.id);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', `已删除规则「${rule.name}」`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '删除规则失败');
    }
  };

  // --- Settings & Token handlers ---
  const handleSaveSettings = async (e: FormEvent) => {
    e.preventDefault();
    const payload: Record<string, unknown> = {
      group_name: groupName.trim() || 'Antigravity 拼车看板',
      cost_currency: costCurrency,
      cost_split_mode: costSplitMode,
      online_threshold_minutes: Math.max(1, Number(onlineMinutes) || 15),
      expose_group_token_to_viewers: exposeGroupToken,
    };

    const parsedMonthlyCost = parseOptionalNonNegNumber(monthlyCost, '套餐月费');
    if (parsedMonthlyCost === 'invalid') return;
    if (parsedMonthlyCost === null) payload.clear_monthly_plan_cost = true;
    else payload.monthly_plan_cost = parsedMonthlyCost;

    const parsedDailyLimit = parseOptionalNonNegInt(dailyLimit, '单人日警戒');
    if (parsedDailyLimit === 'invalid') return;
    if (parsedDailyLimit === null) payload.clear_daily_member_token_limit = true;
    else payload.daily_member_token_limit = parsedDailyLimit;

    const parsedMonthlyLimit = parseOptionalNonNegInt(monthlyLimit, '单人月警戒');
    if (parsedMonthlyLimit === 'invalid') return;
    if (parsedMonthlyLimit === null) payload.clear_monthly_member_token_limit = true;
    else payload.monthly_member_token_limit = parsedMonthlyLimit;

    const parsedGroupMonthlyLimit = parseOptionalNonNegInt(groupMonthlyLimit, '全组月警戒');
    if (parsedGroupMonthlyLimit === 'invalid') return;
    if (parsedGroupMonthlyLimit === null) payload.clear_group_monthly_token_limit = true;
    else payload.group_monthly_token_limit = parsedGroupMonthlyLimit;

    if (newViewerPw) {
      if (newViewerPw.length < 4) {
        flash('err', '查看密码至少 4 位');
        return;
      }
      payload.new_viewer_password = newViewerPw;
    }
    if (newAdminPw) {
      if (newAdminPw.length < 6) {
        flash('err', '管理员密码至少 6 位');
        return;
      }
      payload.new_admin_password = newAdminPw;
    }

    try {
      const updated = await api.updateAdminSettings(payload);
      setSettings(updated);
      setNewViewerPw('');
      setNewAdminPw('');
      flash('ok', '全局设置已保存');
      onDataChanged();
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '保存失败');
    }
  };

  const handleRotateGroupToken = async () => {
    if (!window.confirm('轮换后，所有使用旧通用 Token 的设备需更新为新 Token 才能继续上报，确定继续？')) {
      return;
    }
    try {
      await api.rotateGroupToken();
      await loadAllAdminData();
      flash('ok', '已轮换全局推送 Token');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '轮换失败');
    }
  };

  const handleCreateToken = async (e: FormEvent) => {
    e.preventDefault();
    if (!newTokenName.trim()) return;
    try {
      const created = await api.createAdminToken(
        newTokenName.trim(),
        newTokenUserId ? Number(newTokenUserId) : null
      );
      setFreshToken({
        name: created.name,
        token: created.token,
        import_uri: created.import_uri,
        linux_import_command: created.linux_import_command,
      });
      setNewTokenName('');
      setNewTokenUserId('');
      await loadAllAdminData();
      flash('ok', '专属 Token 已创建，请立即复制保存');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '创建 Token 失败');
    }
  };

  const handleRevokeToken = async (tokenId: number, name: string) => {
    if (!window.confirm(`确认吊销密钥「${name}」？使用该密钥的设备将立即无法上报。`)) return;
    try {
      await api.revokeAdminToken(tokenId);
      await loadAllAdminData();
      flash('ok', `已吊销 ${name}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '吊销失败');
    }
  };

  const filteredDevices = onlyUnassignedDevices ? devices.filter((d) => d.user_id === null) : devices;
  const filteredAccounts = onlyUnassignedAccounts ? accounts.filter(isUnassignedAccount) : accounts;

  return (
    <OverlayShell open={open} onClose={onClose} widthClass="max-w-[680px]" ariaLabel="车主管理">
        {/* Header */}
        <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between gap-3 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="h-8 w-8 rounded-lg bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
              <ShieldCheck className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-[15px] font-semibold">车主管理控制台</h3>
              <p className="text-[12px] text-[var(--muted)]">
                管理设备认领、主账号订阅池、Google 账号主/子归属、使用人与推送密钥
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="h-8 w-8 rounded-lg hover:bg-[var(--hover)] text-[var(--muted)] hover:text-[var(--fg)] flex items-center justify-center cursor-pointer"
            aria-label="关闭"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Viewer -> Admin Elevation Gate */}
        {role !== 'admin' ? (
          <div className="p-6 flex-1 flex flex-col justify-center max-w-[380px] mx-auto w-full">
            <form onSubmit={handleElevate} className="space-y-4">
              <div className="space-y-1">
                <h4 className="text-[14.5px] font-semibold flex items-center gap-1.5">
                  <Lock className="w-4 h-4 text-[var(--accent)]" />
                  输入车主管理员密码
                </h4>
                <p className="text-[12px] text-[var(--muted)]">
                  当前为普通查看权限。验证管理员密码后可查看完整邮箱并配置设备、账号、主账号池与使用人。
                </p>
              </div>
              <input
                type="password"
                autoFocus
                value={adminPassword}
                onChange={(e) => setAdminPassword(e.target.value)}
                placeholder="车主管理员密码"
                className="panel-input w-full h-10 px-3 text-[13px]"
              />
              {authError && (
                <div className="text-[12px] text-[var(--red)] bg-[var(--red-soft)] rounded-lg px-3 py-2">
                  {authError}
                </div>
              )}
              <button
                type="submit"
                disabled={authLoading || !adminPassword}
                className="press w-full h-10 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[13px] font-medium disabled:opacity-45 cursor-pointer"
              >
                {authLoading ? '验证中…' : '解锁管理权限'}
              </button>
            </form>
          </div>
        ) : (
          <>
            {/* 5 Decoupled Tabs */}
            <div className="px-5 pt-3 pb-2 border-b border-[var(--separator)] flex flex-wrap items-center gap-1.5 shrink-0">
              {(
                [
                  {
                    id: 'devices',
                    label: `设备 (${devices.length})`,
                    badge: unassignedDeviceCount,
                    icon: Activity,
                  },
                  {
                    id: 'pools',
                    label: `主账号池 (${pools.length})`,
                    badge: 0,
                    icon: Layers,
                  },
                  {
                    id: 'accounts',
                    label: `账号 (${accounts.length})`,
                    badge: unassignedAccountCount,
                    icon: AtSign,
                  },
                  {
                    id: 'users',
                    label: `使用人 (${users.length})`,
                    badge: 0,
                    icon: Users,
                  },
                  {
                    id: 'guard',
                    label: `本机拦截 (${quotaRules.filter((r) => r.enabled).length})`,
                    badge: 0,
                    icon: ShieldAlert,
                  },
                  {
                    id: 'settings',
                    label: '设置与密钥',
                    badge: 0,
                    icon: Settings2,
                  },
                ] as const
              ).map((t) => {
                const Icon = t.icon;
                const active = tab === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setTab(t.id)}
                    className={`px-2.5 py-1.5 rounded-lg text-[12px] inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                      active
                        ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                        : 'text-[var(--muted)] hover:text-[var(--fg)] hover:bg-[var(--hover)]'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    {t.label}
                    {t.badge > 0 && (
                      <span className="px-1.5 py-0.2 rounded-full bg-[var(--amber-soft)] text-[var(--amber)] text-[11px] font-semibold tabular-nums">
                        {t.badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            {notice && (
              <div
                className={`mx-5 mt-3 px-3.5 py-2 rounded-lg text-[12px] ${
                  notice.kind === 'ok'
                    ? 'bg-[var(--green-soft)] text-[var(--green)]'
                    : 'bg-[var(--red-soft)] text-[var(--red)]'
                }`}
              >
                {notice.text}
              </div>
            )}

            <div className="flex-1 overflow-y-auto p-5 space-y-5">
              {loading && !settings ? (
                <div className="py-10 text-center text-[13px] text-[var(--muted)]">加载配置中…</div>
              ) : tab === 'devices' ? (
                /* ================= TAB 1: DEVICES ================= */
                <div className="space-y-3 text-[12.5px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-[12px] text-[var(--muted)]">
                      为每台设备独立指定「使用人」与「账号」（账号默认跟随本机自动观测，也可人工锁定）
                    </p>
                    {(unassignedDeviceCount > 0 || onlyUnassignedDevices) && (
                      <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--amber)] cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={onlyUnassignedDevices}
                          onChange={(e) => setOnlyUnassignedDevices(e.target.checked)}
                          className="accent-[var(--amber)]"
                        />
                        仅看待分配 ({unassignedDeviceCount})
                      </label>
                    )}
                  </div>

                  {filteredDevices.length === 0 ? (
                    <div className="py-10 text-center text-[var(--faint)]">暂无匹配的设备记录</div>
                  ) : (
                    filteredDevices.map((dev) => {
                      const histMode = deviceHistoryModes[dev.device_id] ?? 'future_only';
                      return (
                        <div
                          key={dev.device_id}
                          className={`rounded-xl border p-3.5 space-y-2.5 ${
                            dev.user_id === null
                              ? 'border-[var(--amber)]/40 bg-[var(--amber-soft)]/20'
                              : 'border-[var(--separator)] bg-[var(--bg)]/45'
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span
                                  className={`w-2 h-2 rounded-full ${
                                    dev.is_online ? 'bg-[var(--green)]' : 'bg-[var(--faint)]'
                                  }`}
                                />
                                <span className="font-medium text-[var(--fg)] truncate">{dev.display_name}</span>
                                <span className="text-[11px] uppercase px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[var(--muted)]">
                                  {dev.platform}
                                </span>
                                {dev.user_id === null && (
                                  <span className="text-[11px] px-1.5 py-0.5 rounded bg-[var(--amber-soft)] text-[var(--amber)] font-medium">
                                    待认领
                                  </span>
                                )}
                                {dev.detected_tier_name && (
                                  <span
                                    className={`text-[11px] px-1.5 py-0.5 rounded ${
                                      dev.tier_mismatch
                                        ? 'bg-[var(--red-soft)] text-[var(--red)] font-medium'
                                        : 'bg-[var(--segment-track)] text-[var(--secondary)]'
                                    }`}
                                  >
                                    {dev.detected_tier_name}
                                    {dev.tier_mismatch ? ' · 套餐不符' : ''}
                                  </span>
                                )}
                                {(dev.distinct_account_count ?? 0) > 1 && (
                                  <span
                                    className="text-[11px] px-1.5 py-0.5 rounded bg-[var(--amber-soft)] text-[var(--amber)]"
                                    title="该设备历史累计观测到多个不同 Google 账号，如预期为一机一号请核对是否曾误切号"
                                  >
                                    历史含 {dev.distinct_account_count} 个账号
                                  </span>
                                )}
                                {dev.guard_status && dev.guard_status !== 'disabled' && (
                                  <span
                                    className={`text-[11px] px-1.5 py-0.5 rounded font-medium ${
                                      dev.guard_status === 'block'
                                        ? 'bg-[var(--red-soft)] text-[var(--red)]'
                                        : dev.guard_status === 'warn'
                                        ? 'bg-[var(--amber-soft)] text-[var(--amber)]'
                                        : 'bg-[var(--green-soft)] text-[var(--green)]'
                                    }`}
                                    title={
                                      dev.guard_matched_rule_name
                                        ? `命中规则：${dev.guard_matched_rule_name}`
                                        : '最近下发的本机预算策略状态'
                                    }
                                  >
                                    {dev.guard_status === 'block'
                                      ? '已拦截'
                                      : dev.guard_status === 'warn'
                                      ? '预警'
                                      : '放行'}
                                  </span>
                                )}
                              </div>
                              <p className="text-[11px] text-[var(--faint)] truncate mt-0.5">
                                {dev.hostname}
                                {dev.member_display_name ? ` · 客户端备注「${dev.member_display_name}」` : ''}
                                {' · '}观测号：{dev.observed_account_email ?? '无'}
                                {' · '}最近上报 {relativeTime(dev.last_received_at)}
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleDeleteDevice(dev)}
                              className="h-7 w-7 rounded-md border border-[var(--line)] hover:border-[var(--red)] text-[var(--muted)] hover:text-[var(--red)] flex items-center justify-center cursor-pointer shrink-0"
                              title="删除退役设备及其用量"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>

                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-2 border-t border-[var(--separator)]">
                            <div className="space-y-1">
                              <label className="block text-[11px] text-[var(--muted)]">归属使用人</label>
                              <select
                                value={dev.user_id ?? ''}
                                onChange={(e) => handleUpdateDeviceUser(dev.device_id, e.target.value)}
                                className="panel-input h-8 px-2 text-[12px] w-full"
                              >
                                <option value="">— 待分配使用人 —</option>
                                {users.map((u) => (
                                  <option key={u.id} value={u.id}>
                                    {u.name}
                                  </option>
                                ))}
                              </select>
                            </div>

                            <div className="space-y-1">
                              <label className="block text-[11px] text-[var(--muted)]">
                                账号归属（{dev.pool_name ? `属 ${dev.pool_name}` : '未归池'}）
                              </label>
                              <select
                                value={dev.manual_account_id ?? ''}
                                onChange={(e) => handleUpdateDeviceAccount(dev, e.target.value)}
                                className="panel-input h-8 px-2 text-[12px] w-full"
                              >
                                <option value="">
                                  自动跟随观测 ({dev.observed_account_email ?? '暂无'})
                                </option>
                                {accounts.map((a) => (
                                  <option key={a.id} value={a.id}>
                                    锁定：{a.email}
                                    {a.pool_name ? ` [${a.pool_name}]` : ''}
                                  </option>
                                ))}
                              </select>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--muted)]">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span>改账号时历史策略：</span>
                              <select
                                value={histMode}
                                onChange={(e) =>
                                  setDeviceHistoryModes((prev) => ({
                                    ...prev,
                                    [dev.device_id]: e.target.value as HistoryReattribMode,
                                  }))
                                }
                                className="panel-input h-6 px-1.5 text-[11px]"
                              >
                                <option value="future_only">仅从现在生效</option>
                                <option value="backfill_unassigned">仅补归未识别历史</option>
                                <option value="reassign_all">重归该设备全部历史</option>
                              </select>
                              {histMode !== 'future_only' && dev.effective_account_id && (
                                <button
                                  type="button"
                                  onClick={() => handleApplyDeviceHistoryMode(dev)}
                                  className="h-6 px-2 rounded border border-[var(--line)] bg-[var(--card)] text-[11px] text-[var(--secondary)] hover:text-[var(--fg)] cursor-pointer"
                                >
                                  应用到当前号
                                </button>
                              )}
                            </div>
                            {dev.unassigned_account_tokens > 0 && dev.effective_account_id && (
                              <button
                                type="button"
                                onClick={() => handleBackfillDeviceUnassigned(dev)}
                                className="text-[11px] text-[var(--accent)] hover:underline cursor-pointer"
                              >
                                补归 {formatTokens(dev.unassigned_account_tokens, true)} 未识别历史到当前号
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              ) : tab === 'pools' ? (
                /* ================= TAB 2: SUBSCRIPTION POOLS ================= */
                <div className="space-y-4 text-[12.5px]">
                  <form
                    onSubmit={handleCreatePool}
                    className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-3"
                  >
                    <div className="font-medium text-[var(--fg)]">
                      新建主账号订阅池（每个独立付费订阅一个池，含家庭组或独享订阅）
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      <input
                        type="text"
                        placeholder="池名称，如 Ultra 20x 1号车"
                        value={newPoolName}
                        onChange={(e) => setNewPoolName(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px]"
                      />
                      <select
                        value={newPoolPlan}
                        onChange={(e) => setNewPoolPlan(e.target.value as PoolPlanType)}
                        className="panel-input h-8 px-2 text-[12px]"
                      >
                        <option value="ultra_20x">Google AI Ultra 20x</option>
                        <option value="ultra_5x">Google AI Ultra 5x</option>
                        <option value="ultra">Google AI Ultra</option>
                        <option value="pro">Google AI Pro</option>
                        <option value="free">Free</option>
                        <option value="custom">自定义</option>
                      </select>
                      <select
                        value={newPoolPrimaryAcc}
                        onChange={(e) => {
                          const val = e.target.value;
                          setNewPoolPrimaryAcc(val);
                          const matched = accounts.find((a) => String(a.id) === val);
                          if (matched?.inferred_plan_type) {
                            setNewPoolPlan(matched.inferred_plan_type);
                          }
                        }}
                        className="panel-input h-8 px-2 text-[12px]"
                      >
                        <option value="">主账号（可稍后指定）</option>
                        {accounts.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.email}
                            {a.detected_tier_name ? ` (${a.detected_tier_name})` : ''}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        placeholder="本池月费（可选）"
                        value={newPoolCost}
                        onChange={(e) => setNewPoolCost(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px] tabular-nums"
                      />
                      <select
                        value={newPoolCurrency}
                        onChange={(e) => setNewPoolCurrency(e.target.value as CostCurrency)}
                        className="panel-input h-8 px-2 text-[12px]"
                      >
                        <option value="USD">USD ($)</option>
                        <option value="CNY">CNY (¥)</option>
                      </select>
                      <input
                        type="number"
                        min="0"
                        placeholder="5h 警戒 Token"
                        value={newPool5hLimit}
                        onChange={(e) => setNewPool5hLimit(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px] tabular-nums"
                      />
                      <input
                        type="number"
                        min="0"
                        placeholder="周警戒 Token"
                        value={newPoolWeekLimit}
                        onChange={(e) => setNewPoolWeekLimit(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px] tabular-nums"
                      />
                    </div>
                    <button
                      type="submit"
                      disabled={!newPoolName.trim()}
                      className="press h-8 px-3.5 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-40 cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      创建订阅池
                    </button>
                  </form>

                  <div className="space-y-2.5">
                    {pools.length === 0 ? (
                      <div className="py-8 text-center text-[var(--faint)]">尚未创建主账号订阅池</div>
                    ) : (
                      pools.map((p) => {
                        const isEditing = editingPoolId === p.id;
                        return (
                          <div
                            key={p.id}
                            className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/40 p-3.5 space-y-2.5"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-2.5 min-w-0">
                                <span
                                  className="w-3 h-3 rounded-full shrink-0"
                                  style={{ backgroundColor: memberColorVar(p.color) }}
                                />
                                <div className="min-w-0">
                                  <div className="flex items-center gap-1.5 flex-wrap">
                                    <span className="font-medium text-[var(--fg)] truncate">{p.name}</span>
                                    <span className="px-1.5 py-0.2 rounded bg-[var(--accent-soft)] text-[var(--accent)] text-[11px]">
                                      {planTypeLabel(p.plan_type)}
                                    </span>
                                    {(p.tier_mismatch_count ?? 0) > 0 && (
                                      <span className="px-1.5 py-0.5 rounded bg-[var(--red-soft)] text-[11px] text-[var(--red)] font-medium">
                                        {p.tier_mismatch_count} 号套餐不符
                                      </span>
                                    )}
                                    {p.is_hidden && (
                                      <span className="px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[11px] text-[var(--faint)]">
                                        已隐藏
                                      </span>
                                    )}
                                  </div>
                                  <p className="text-[11px] text-[var(--faint)] truncate">
                                    主账号：{p.primary_account_email ?? '未指定'} · {p.account_count} 个账号
                                    {p.monthly_cost ? ` · 月费 ${p.cost_currency === 'CNY' ? '¥' : '$'}${p.monthly_cost}` : ''}
                                  </p>
                                </div>
                              </div>
                              <div className="flex items-center gap-1.5 shrink-0">
                                <button
                                  type="button"
                                  onClick={() => (isEditing ? setEditingPoolId(null) : startEditPool(p))}
                                  className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--secondary)] cursor-pointer"
                                >
                                  {isEditing ? '取消' : '编辑'}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => toggleHidePool(p)}
                                  className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--muted)] cursor-pointer"
                                >
                                  {p.is_hidden ? '恢复' : '隐藏'}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleDeletePool(p)}
                                  className="h-7 w-7 rounded-md border border-[var(--line)] hover:border-[var(--red)] text-[var(--muted)] hover:text-[var(--red)] flex items-center justify-center cursor-pointer"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              </div>
                            </div>

                            {isEditing && (
                              <div className="pt-2.5 border-t border-[var(--separator)] space-y-2.5">
                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                                  <input
                                    type="text"
                                    value={editPoolName}
                                    onChange={(e) => setEditPoolName(e.target.value)}
                                    placeholder="池名称"
                                    className="panel-input h-8 px-2.5 text-[12px]"
                                  />
                                  <select
                                    value={editPoolPlan}
                                    onChange={(e) => setEditPoolPlan(e.target.value as PoolPlanType)}
                                    className="panel-input h-8 px-2 text-[12px]"
                                  >
                                    <option value="ultra_20x">Ultra 20x</option>
                                    <option value="ultra_5x">Ultra 5x</option>
                                    <option value="ultra">Ultra</option>
                                    <option value="pro">Pro</option>
                                    <option value="free">Free</option>
                                    <option value="custom">自定义</option>
                                  </select>
                                  <select
                                    value={editPoolPrimaryAcc}
                                    onChange={(e) => setEditPoolPrimaryAcc(e.target.value)}
                                    className="panel-input h-8 px-2 text-[12px]"
                                  >
                                    <option value="">不指定主账号</option>
                                    {accounts.map((a) => (
                                      <option key={a.id} value={a.id}>
                                        {a.email}
                                      </option>
                                    ))}
                                  </select>
                                </div>
                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                                  <input
                                    type="number"
                                    step="0.01"
                                    min="0"
                                    placeholder="月费（留空不开启）"
                                    value={editPoolCost}
                                    onChange={(e) => setEditPoolCost(e.target.value)}
                                    className="panel-input h-8 px-2.5 text-[12px] tabular-nums"
                                  />
                                  <select
                                    value={editPoolCurrency}
                                    onChange={(e) => setEditPoolCurrency(e.target.value as CostCurrency)}
                                    className="panel-input h-8 px-2 text-[12px]"
                                  >
                                    <option value="USD">USD ($)</option>
                                    <option value="CNY">CNY (¥)</option>
                                  </select>
                                  <select
                                    value={editPoolSplit}
                                    onChange={(e) => setEditPoolSplit(e.target.value as CostSplitMode)}
                                    className="panel-input h-8 px-2 text-[12px]"
                                  >
                                    <option value="total_tokens">按总 Token 分摊</option>
                                    <option value="weighted_usage">按加权消耗分摊</option>
                                  </select>
                                </div>
                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                                  <input
                                    type="number"
                                    min="0"
                                    placeholder="5h 警戒 Token"
                                    value={editPool5hLimit}
                                    onChange={(e) => setEditPool5hLimit(e.target.value)}
                                    className="panel-input h-8 px-2.5 text-[12px] tabular-nums"
                                  />
                                  <input
                                    type="number"
                                    min="0"
                                    placeholder="周警戒 Token"
                                    value={editPoolWeekLimit}
                                    onChange={(e) => setEditPoolWeekLimit(e.target.value)}
                                    className="panel-input h-8 px-2.5 text-[12px] tabular-nums"
                                  />
                                  <input
                                    type="number"
                                    min="0"
                                    placeholder="月警戒 Token"
                                    value={editPoolMonthLimit}
                                    onChange={(e) => setEditPoolMonthLimit(e.target.value)}
                                    className="panel-input h-8 px-2.5 text-[12px] tabular-nums"
                                  />
                                </div>
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    {MEMBER_COLOR_TOKENS.map((c) => (
                                      <button
                                        key={c}
                                        type="button"
                                        onClick={() => setEditPoolColor(c)}
                                        className={`w-5 h-5 rounded-full cursor-pointer ${
                                          editPoolColor === c ? 'ring-2 ring-[var(--fg)] scale-110' : 'opacity-75'
                                        }`}
                                        style={{ backgroundColor: memberColorVar(c) }}
                                      />
                                    ))}
                                  </div>
                                  <button
                                    type="button"
                                    onClick={() => handleSavePool(p.id)}
                                    className="press h-8 px-3.5 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium cursor-pointer"
                                  >
                                    保存修改
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              ) : tab === 'accounts' ? (
                /* ================= TAB 3: GOOGLE ACCOUNTS ================= */
                <div className="space-y-4 text-[12.5px]">
                  <form
                    onSubmit={handleCreateAccount}
                    className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-2.5"
                  >
                    <div className="font-medium text-[var(--fg)]">预录 Google 账号（设备上报新邮箱也会自动登记于此）</div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="email"
                        placeholder="邮箱，如 sub1@gmail.com"
                        value={newAccEmail}
                        onChange={(e) => setNewAccEmail(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px]"
                      />
                      <input
                        type="text"
                        placeholder="备注名（可选，如 1号车-子号A）"
                        value={newAccLabel}
                        onChange={(e) => setNewAccLabel(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px]"
                      />
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <select
                        value={newAccRole}
                        onChange={(e) => setNewAccRole(e.target.value as AccountRole)}
                        className="panel-input h-8 px-2 text-[12px]"
                      >
                        <option value="primary">主账号 (订阅持有者)</option>
                        <option value="family_member">家庭子账号</option>
                        <option value="standalone">独立账号</option>
                        <option value="unknown">待标注</option>
                      </select>
                      <select
                        value={newAccPoolId}
                        onChange={(e) => setNewAccPoolId(e.target.value)}
                        className="panel-input h-8 px-2 text-[12px] flex-1 min-w-[130px]"
                      >
                        <option value="">暂不归入主账号池</option>
                        {pools.map((p) => (
                          <option key={p.id} value={p.id}>
                            归入池：{p.name}
                          </option>
                        ))}
                      </select>
                      <select
                        value={newAccDefaultUserId}
                        onChange={(e) => setNewAccDefaultUserId(e.target.value)}
                        className="panel-input h-8 px-2 text-[12px] flex-1 min-w-[130px]"
                        title="一机一号模式下，使用此账号的新设备上报将自动归属该使用人"
                      >
                        <option value="">默认使用人（可选）</option>
                        {users.map((u) => (
                          <option key={u.id} value={u.id}>
                            自动归人：{u.name}
                          </option>
                        ))}
                      </select>
                      <button
                        type="submit"
                        disabled={!newAccEmail.trim()}
                        className="press h-8 px-3 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-40 cursor-pointer"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        新增
                      </button>
                    </div>
                  </form>

                  <div className="flex items-center justify-between">
                    <span className="text-[12px] text-[var(--muted)]">
                      为每个账号指定角色与所属主账号池，即可自动合并同一家庭组用量
                    </span>
                    {(unassignedAccountCount > 0 || onlyUnassignedAccounts) && (
                      <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--amber)] cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={onlyUnassignedAccounts}
                          onChange={(e) => setOnlyUnassignedAccounts(e.target.checked)}
                          className="accent-[var(--amber)]"
                        />
                        仅看待归池 ({unassignedAccountCount})
                      </label>
                    )}
                  </div>

                  <div className="space-y-2">
                    {filteredAccounts.length === 0 ? (
                      <div className="py-8 text-center text-[var(--faint)]">暂无账号记录</div>
                    ) : (
                      filteredAccounts.map((acc) => (
                        <div
                          key={acc.id}
                          className={`rounded-xl border p-3 space-y-2 ${
                            isUnassignedAccount(acc)
                              ? 'border-[var(--amber)]/35 bg-[var(--amber-soft)]/15'
                              : 'border-[var(--separator)] bg-[var(--bg)]/40'
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span className="font-medium text-[var(--fg)] truncate">{acc.email}</span>
                                {acc.detected_tier_name && (
                                  <span
                                    className={`px-1.5 py-0.2 rounded text-[11px] ${
                                      acc.tier_mismatch
                                        ? 'bg-[var(--red-soft)] text-[var(--red)] font-medium'
                                        : 'bg-[var(--segment-track)] text-[var(--secondary)]'
                                    }`}
                                    title={
                                      acc.tier_mismatch
                                        ? `实测套餐与当前所属池档位（${planTypeLabel(acc.pool_plan_type)}）不符`
                                        : `实测套餐：${acc.detected_tier_name}${acc.detected_tier_id ? ` (${acc.detected_tier_id})` : ''}`
                                    }
                                  >
                                    {acc.detected_tier_name}
                                    {acc.tier_mismatch ? ' · 与池档位不符' : ''}
                                  </span>
                                )}
                              </div>
                              <p className="text-[11px] text-[var(--faint)] truncate">
                                {acc.label ? `备注：${acc.label} · ` : ''}
                                {acc.account_name ? `显示名：${acc.account_name} · ` : ''}
                                当前绑定 {acc.device_count} 台设备 · 最近活跃 {relativeTime(acc.last_seen_at)}
                              </p>
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              {acc.pool_id === null && (
                                <button
                                  type="button"
                                  onClick={() => handleQuickCreatePoolForAccount(acc)}
                                  className="h-7 px-2 rounded-md border border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)] text-[11px] font-medium hover:opacity-90 cursor-pointer"
                                  title="为该独立付费账号一键创建单主号订阅池"
                                >
                                  一键建独立池
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => handleDeleteAccount(acc)}
                                className="h-7 w-7 rounded-md border border-[var(--line)] hover:border-[var(--red)] text-[var(--muted)] hover:text-[var(--red)] flex items-center justify-center cursor-pointer"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>

                          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1.5 border-t border-[var(--separator)]">
                            <select
                              value={acc.role}
                              onChange={(e) =>
                                handleQuickUpdateAccount(
                                  acc.id,
                                  { role: e.target.value },
                                  `已更新 ${acc.email} 的账号角色`
                                )
                              }
                              className="panel-input h-7 px-2 text-[12px]"
                            >
                              <option value="primary">角色：主账号 (订阅持有者)</option>
                              <option value="family_member">角色：家庭子账号</option>
                              <option value="standalone">角色：独立账号</option>
                              <option value="unknown">角色：待标注</option>
                            </select>

                            <select
                              value={acc.pool_id ?? ''}
                              onChange={(e) =>
                                handleQuickUpdateAccount(
                                  acc.id,
                                  e.target.value === ''
                                    ? { clear_pool: true }
                                    : { pool_id: Number(e.target.value) },
                                  `已更新 ${acc.email} 的所属订阅池`
                                )
                              }
                              className="panel-input h-7 px-2 text-[12px]"
                            >
                              <option value="">— 待归入订阅池 —</option>
                              {pools.map((p) => (
                                <option key={p.id} value={p.id}>
                                  所属池：{p.name}
                                </option>
                              ))}
                            </select>

                            <select
                              value={acc.default_user_id ?? ''}
                              onChange={(e) =>
                                handleQuickUpdateAccount(
                                  acc.id,
                                  e.target.value === ''
                                    ? { clear_default_user: true }
                                    : { default_user_id: Number(e.target.value) },
                                  `已更新 ${acc.email} 的默认使用人`
                                )
                              }
                              className="panel-input h-7 px-2 text-[12px]"
                              title="一机一号模式下，使用此账号的新设备或待分配设备将自动归属该使用人"
                            >
                              <option value="">默认使用人：未绑定</option>
                              {users.map((u) => (
                                <option key={u.id} value={u.id}>
                                  自动归人：{u.name}
                                </option>
                              ))}
                            </select>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              ) : tab === 'users' ? (
                /* ================= TAB 4: USERS ================= */
                <div className="space-y-4 text-[12.5px]">
                  <form
                    onSubmit={handleCreateUser}
                    className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-2.5"
                  >
                    <div className="font-medium text-[var(--fg)]">新建使用人（与 Google 邮箱完全解耦）</div>
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        placeholder="姓名或昵称，如 张三"
                        value={newUserName}
                        onChange={(e) => setNewUserName(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px] flex-1 min-w-[150px]"
                      />
                      <div className="flex items-center gap-1">
                        {MEMBER_COLOR_TOKENS.slice(0, 6).map((c) => (
                          <button
                            key={c}
                            type="button"
                            onClick={() => setNewUserColor(c)}
                            className={`w-5 h-5 rounded-full cursor-pointer ${
                              newUserColor === c ? 'ring-2 ring-[var(--fg)] scale-110' : 'opacity-70'
                            }`}
                            style={{ backgroundColor: memberColorVar(c) }}
                          />
                        ))}
                      </div>
                      <button
                        type="submit"
                        disabled={!newUserName.trim()}
                        className="press h-8 px-3 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-40 cursor-pointer"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        新建
                      </button>
                    </div>
                  </form>

                  {users.length >= 2 && (
                    <div className="rounded-[14px] bg-[var(--bg-tint)] p-3.5 space-y-2.5">
                      <div className="flex items-center gap-1.5 font-medium text-[var(--fg)]">
                        <GitMerge className="w-3.5 h-3.5 text-[var(--accent)]" />
                        合并重复使用人（例如合并旧版迁移过来的重复条目）
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <select
                          value={mergeSourceId}
                          onChange={(e) => setMergeSourceId(e.target.value)}
                          className="panel-input h-8 px-2 text-[12px] flex-1 min-w-[130px]"
                        >
                          <option value="">选择源使用人（将被合并）</option>
                          {users.map((u) => (
                            <option key={u.id} value={u.id}>
                              {u.name} ({u.device_count} 台设备)
                            </option>
                          ))}
                        </select>
                        <span className="text-[var(--faint)]">→</span>
                        <select
                          value={mergeTargetId}
                          onChange={(e) => setMergeTargetId(e.target.value)}
                          className="panel-input h-8 px-2 text-[12px] flex-1 min-w-[130px]"
                        >
                          <option value="">选择目标使用人（保留）</option>
                          {users.map((u) => (
                            <option key={u.id} value={u.id}>
                              {u.name} ({u.device_count} 台设备)
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          onClick={handleMergeUsers}
                          className="press h-8 px-3 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium cursor-pointer"
                        >
                          执行合并
                        </button>
                      </div>
                    </div>
                  )}

                  <div className="space-y-2.5">
                    {users.map((u) => {
                      const isEditing = editingUserId === u.id;
                      return (
                        <div
                          key={u.id}
                          className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/40 p-3.5 space-y-2.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2.5 min-w-0">
                              <span
                                className="w-3 h-3 rounded-full shrink-0"
                                style={{ backgroundColor: memberColorVar(u.color) }}
                              />
                              <div className="min-w-0">
                                <div className="flex items-center gap-1.5">
                                  <span className="font-medium text-[var(--fg)] truncate">{u.name}</span>
                                  {u.is_hidden && (
                                    <span className="px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[11px] text-[var(--faint)]">
                                      已隐藏
                                    </span>
                                  )}
                                </div>
                                <p className="text-[11px] text-[var(--faint)]">
                                  {u.online_device_count}/{u.device_count} 台设备在线
                                </p>
                              </div>
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <button
                                type="button"
                                onClick={() => (isEditing ? setEditingUserId(null) : startEditUser(u))}
                                className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--secondary)] cursor-pointer"
                              >
                                {isEditing ? '取消' : '编辑'}
                              </button>
                              <button
                                type="button"
                                onClick={() => toggleHideUser(u)}
                                className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--muted)] cursor-pointer"
                              >
                                {u.is_hidden ? '恢复' : '隐藏'}
                              </button>
                              <button
                                type="button"
                                onClick={() => handleDeleteUser(u)}
                                className="h-7 w-7 rounded-md border border-[var(--line)] hover:border-[var(--red)] text-[var(--muted)] hover:text-[var(--red)] flex items-center justify-center cursor-pointer"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>

                          {isEditing && (
                            <div className="pt-2.5 border-t border-[var(--separator)] space-y-3">
                              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                                <div>
                                  <label className="block text-[11px] text-[var(--muted)] mb-1">姓名 / 昵称</label>
                                  <input
                                    type="text"
                                    value={editUserName}
                                    onChange={(e) => setEditUserName(e.target.value)}
                                    className="panel-input w-full h-8 px-2.5 text-[12px]"
                                  />
                                </div>
                                <div>
                                  <label className="block text-[11px] text-[var(--muted)] mb-1">图表示色</label>
                                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                                    {MEMBER_COLOR_TOKENS.map((c) => (
                                      <button
                                        key={c}
                                        type="button"
                                        onClick={() => setEditUserColor(c)}
                                        className={`w-5 h-5 rounded-full cursor-pointer ${
                                          editUserColor === c ? 'ring-2 ring-[var(--fg)] scale-110' : 'opacity-75'
                                        }`}
                                        style={{ backgroundColor: memberColorVar(c) }}
                                      />
                                    ))}
                                  </div>
                                </div>
                              </div>
                              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                                <input
                                  type="number"
                                  min="0"
                                  placeholder="个人日警戒 Token（留空沿用全局）"
                                  value={editUserDaily}
                                  onChange={(e) => setEditUserDaily(e.target.value)}
                                  className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                                />
                                <input
                                  type="number"
                                  min="0"
                                  placeholder="个人月警戒 Token（留空沿用全局）"
                                  value={editUserMonthly}
                                  onChange={(e) => setEditUserMonthly(e.target.value)}
                                  className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                                />
                              </div>
                              <button
                                type="button"
                                onClick={() => saveEditUser(u.id)}
                                className="press h-8 px-3.5 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium cursor-pointer"
                              >
                                保存修改
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : tab === 'guard' ? (
                /* ================= TAB 5: QUOTA GUARD ================= */
                <div className="space-y-5 text-[12.5px]">
                  <div className="rounded-xl border border-[var(--amber)]/35 bg-[var(--amber-soft)]/35 px-3.5 py-2.5 text-[12px] text-[var(--secondary)] space-y-1">
                    <div className="font-medium text-[var(--fg)] flex items-center gap-1.5">
                      <ShieldAlert className="w-3.5 h-3.5 text-[var(--amber)]" />
                      能力边界：自定义 Token 预算本机拦截（仅覆盖普通会话）
                    </div>
                    <p className="text-[11.5px] text-[var(--muted)] leading-relaxed">
                      通过客户端全局 Hook 在桌面 App / CLI 普通会话发起前拦截超额请求（属熟人防君子自律机制；子代理工作流暂未纳入）。
                      其中 <code>5h</code> 窗口按「近 5 个整点小时」桶统计，与 Google 原生配额相互独立。
                    </p>
                  </div>

                  {/* Global Guard Settings */}
                  <form onSubmit={handleSaveGuardSettings} className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="font-medium text-[var(--fg)]">全局本机拦截总开关与同步参数</div>
                        <div className="text-[11px] text-[var(--faint)]">
                          总开关关闭时，面板仍计算水位供预览，但不会向任何客户端下发熔断指令
                        </div>
                      </div>
                      <label className="inline-flex items-center gap-2 cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={guardEnabled}
                          onChange={(e) => setGuardEnabled(e.target.checked)}
                          className="accent-[var(--accent)] w-4 h-4"
                        />
                        <span className="font-medium text-[var(--fg)]">
                          {guardEnabled ? '已启用策略裁决' : '暂未启用'}
                        </span>
                      </label>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">断网 / 缓存过期兜底</label>
                        <select
                          value={guardFailMode}
                          onChange={(e) => setGuardFailMode(e.target.value as GuardFailMode)}
                          className="panel-input w-full h-8 px-2 text-[12px]"
                        >
                          <option value="open">放行并告警（Fail-Open）</option>
                          <option value="closed">保守拦截（Fail-Closed）</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">策略缓存有效期（秒）</label>
                        <input
                          type="number"
                          min="60"
                          max="86400"
                          value={guardTtlSeconds}
                          onChange={(e) => setGuardTtlSeconds(e.target.value)}
                          className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">提频触发水位（%）</label>
                        <input
                          type="number"
                          min="50"
                          max="100"
                          step="1"
                          value={guardFastSyncPct}
                          onChange={(e) => setGuardFastSyncPct(e.target.value)}
                          className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">临近超额同步间隔（秒）</label>
                        <input
                          type="number"
                          min="15"
                          max="300"
                          value={guardFastSyncInterval}
                          onChange={(e) => setGuardFastSyncInterval(e.target.value)}
                          className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                        />
                      </div>
                    </div>

                    <button
                      type="submit"
                      className="press h-8 px-3.5 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium cursor-pointer"
                    >
                      保存全局拦截设置
                    </button>
                  </form>

                  {/* Create Rule Form */}
                  <form onSubmit={handleCreateQuotaRule} className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-3">
                    <div className="font-medium text-[var(--fg)]">新增预算规则（默认「仅预警」，确认后再切换「本机拦截」）</div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      <input
                        type="text"
                        placeholder="规则名称，如：小王本周拼车份额"
                        value={newRuleName}
                        onChange={(e) => setNewRuleName(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px]"
                      />
                      <select
                        value={newRuleScope}
                        onChange={(e) => {
                          setNewRuleScope(e.target.value as QuotaRuleScopeType);
                          setNewRuleDeviceId('');
                          setNewRuleUserId('');
                          setNewRuleAccountId('');
                          setNewRulePoolId('');
                        }}
                        className="panel-input h-8 px-2 text-[12px]"
                      >
                        <option value="device">按单台设备（device）</option>
                        <option value="user">按使用人（user）</option>
                        <option value="user_pool">按使用人在订阅池份额（user_pool）</option>
                        <option value="account">按 Google 账号（account）</option>
                        <option value="pool">按整座订阅池（pool）</option>
                      </select>
                    </div>

                    {/* Target selectors */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      {newRuleScope === 'device' && (
                        <select
                          value={newRuleDeviceId}
                          onChange={(e) => setNewRuleDeviceId(e.target.value)}
                          className="panel-input h-8 px-2 text-[12px] sm:col-span-2"
                        >
                          <option value="">选择目标设备…</option>
                          {devices.map((d) => (
                            <option key={d.device_id} value={d.device_id}>
                              {d.display_name} ({d.user_name ?? '待分配'})
                            </option>
                          ))}
                        </select>
                      )}
                      {(newRuleScope === 'user' || newRuleScope === 'user_pool') && (
                        <select
                          value={newRuleUserId}
                          onChange={(e) => setNewRuleUserId(e.target.value)}
                          className={`panel-input h-8 px-2 text-[12px] ${newRuleScope === 'user' ? 'sm:col-span-2' : ''}`}
                        >
                          <option value="">选择使用人…</option>
                          {users.map((u) => (
                            <option key={u.id} value={u.id}>
                              {u.name}
                            </option>
                          ))}
                        </select>
                      )}
                      {(newRuleScope === 'pool' || newRuleScope === 'user_pool') && (
                        <select
                          value={newRulePoolId}
                          onChange={(e) => setNewRulePoolId(e.target.value)}
                          className={`panel-input h-8 px-2 text-[12px] ${newRuleScope === 'pool' ? 'sm:col-span-2' : ''}`}
                        >
                          <option value="">选择订阅池…</option>
                          {pools.map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name}
                            </option>
                          ))}
                        </select>
                      )}
                      {newRuleScope === 'account' && (
                        <select
                          value={newRuleAccountId}
                          onChange={(e) => setNewRuleAccountId(e.target.value)}
                          className="panel-input h-8 px-2 text-[12px] sm:col-span-2"
                        >
                          <option value="">选择 Google 账号…</option>
                          {accounts.map((a) => (
                            <option key={a.id} value={a.id}>
                              {a.display_name} ({a.email})
                            </option>
                          ))}
                        </select>
                      )}
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">统计窗口</label>
                        <select
                          value={newRuleWindow}
                          onChange={(e) => setNewRuleWindow(e.target.value as QuotaRuleWindowKind)}
                          className="panel-input w-full h-8 px-2 text-[12px]"
                        >
                          <option value="5h">近 5 个整点小时</option>
                          <option value="today">今日</option>
                          <option value="week">本周</option>
                          <option value="month">本月</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">计算口径</label>
                        <select
                          value={newRuleMetric}
                          onChange={(e) => setNewRuleMetric(e.target.value as QuotaRuleMetric)}
                          className="panel-input w-full h-8 px-2 text-[12px]"
                        >
                          <option value="total_tokens">总 Tokens</option>
                          <option value="weighted_usage">加权 Tokens (1:4:0.1)</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">上限（支持 K/M/B）</label>
                        <input
                          type="text"
                          value={newRuleLimitText}
                          onChange={(e) => setNewRuleLimitText(e.target.value)}
                          placeholder="如 50M"
                          className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--muted)] mb-1">触发动作</label>
                        <select
                          value={newRuleAction}
                          onChange={(e) => setNewRuleAction(e.target.value as QuotaRuleAction)}
                          className="panel-input w-full h-8 px-2 text-[12px]"
                        >
                          <option value="warn">仅预警（默认）</option>
                          <option value="block">超额本机拦截</option>
                        </select>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--faint)]">
                        <span>常用预设：</span>
                        {['10M', '50M', '100M', '300M'].map((preset) => (
                          <button
                            key={preset}
                            type="button"
                            onClick={() => setNewRuleLimitText(preset)}
                            className="px-2 py-0.5 rounded border border-[var(--line)] hover:border-[var(--accent)] text-[var(--secondary)] cursor-pointer"
                          >
                            {preset}
                          </button>
                        ))}
                        <span className="ml-2">预警水位</span>
                        <input
                          type="number"
                          min="1"
                          max="100"
                          step="1"
                          value={newRuleWarnPct}
                          onChange={(e) => setNewRuleWarnPct(e.target.value)}
                          className="panel-input w-14 h-6 px-1.5 text-[11px] tabular-nums"
                        />
                        <span>%</span>
                      </div>
                      <button
                        type="submit"
                        disabled={!newRuleName.trim()}
                        className="press h-8 px-3.5 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-40 cursor-pointer"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        添加规则
                      </button>
                    </div>
                  </form>

                  {/* Rules List */}
                  <div className="space-y-2.5">
                    {quotaRules.length === 0 ? (
                      <div className="py-8 text-center text-[var(--faint)] rounded-xl border border-dashed border-[var(--separator)]">
                        暂无自定义预算规则，可在上方添加
                      </div>
                    ) : (
                      quotaRules.map((rule) => {
                        const pct = Math.min(rule.ratio * 100, 100);
                        const barColor =
                          rule.status === 'exceeded'
                            ? 'var(--red)'
                            : rule.status === 'warning'
                            ? 'var(--amber)'
                            : 'var(--accent)';
                        return (
                          <div
                            key={rule.id}
                            className={`rounded-xl border p-3.5 space-y-2 ${
                              rule.enabled
                                ? 'border-[var(--separator)] bg-[var(--bg)]/55'
                                : 'border-[var(--separator)] bg-[var(--bg)]/25 opacity-65'
                            }`}
                          >
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0 space-y-0.5">
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  <span className="font-medium text-[var(--fg)]">{rule.name}</span>
                                  <span className="text-[11px] px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[var(--secondary)]">
                                    {rule.scope_label} · {rule.target_label}
                                  </span>
                                  <span className="text-[11px] px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[var(--muted)]">
                                    {rule.window_label} · {rule.metric_label}
                                  </span>
                                  <span
                                    className={`text-[11px] px-1.5 py-0.5 rounded font-medium ${
                                      rule.action === 'block'
                                        ? 'bg-[var(--red-soft)] text-[var(--red)]'
                                        : 'bg-[var(--amber-soft)] text-[var(--amber)]'
                                    }`}
                                  >
                                    {rule.action === 'block' ? '超额拦截' : '仅预警'}
                                  </span>
                                </div>
                                <div className="text-[11.5px] text-[var(--muted)] tabular-nums">
                                  已用 {formatTokens(rule.used, false)} / 上限 {formatTokens(rule.limit, false)}（
                                  {(rule.ratio * 100).toFixed(1)}%）
                                </div>
                              </div>
                                <div className="flex items-center gap-1.5 shrink-0">
                                  <button
                                    type="button"
                                    onClick={() => startEditRule(rule)}
                                    className="h-7 w-7 rounded-md border border-[var(--line)] hover:border-[var(--accent)] text-[var(--muted)] hover:text-[var(--fg)] flex items-center justify-center cursor-pointer"
                                    title="编辑规则"
                                  >
                                    <Pencil className="w-3.5 h-3.5" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleToggleRuleAction(rule)}
                                    className="h-7 px-2 rounded-md border border-[var(--line)] hover:border-[var(--accent)] text-[11.5px] text-[var(--secondary)] cursor-pointer"
                                  >
                                    {rule.action === 'block' ? '改仅预警' : '开拦截'}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleToggleRuleEnabled(rule)}
                                    className="h-7 px-2 rounded-md border border-[var(--line)] hover:border-[var(--accent)] text-[11.5px] text-[var(--secondary)] cursor-pointer"
                                  >
                                    {rule.enabled ? '停用' : '启用'}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleDeleteQuotaRule(rule)}
                                    className="h-7 w-7 rounded-md border border-[var(--line)] hover:border-[var(--red)] text-[var(--muted)] hover:text-[var(--red)] flex items-center justify-center cursor-pointer"
                                    title="删除规则"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                  </button>
                                </div>
                              </div>
                              {editingRuleId === rule.id && (
                                <form
                                  onSubmit={(e) => handleSaveRule(e, rule.id)}
                                  className="rounded-lg bg-[var(--bg-tint)] border border-[var(--separator)] p-3 space-y-2.5"
                                >
                                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                    <input
                                      type="text"
                                      value={editRuleName}
                                      onChange={(e) => setEditRuleName(e.target.value)}
                                      placeholder="规则名称"
                                      className="panel-input h-8 px-2.5 text-[12px]"
                                    />
                                    <div className="grid grid-cols-2 gap-2">
                                      <select
                                        value={editRuleWindow}
                                        onChange={(e) => setEditRuleWindow(e.target.value as QuotaRuleWindowKind)}
                                        className="panel-input h-8 px-2 text-[12px]"
                                      >
                                        <option value="5h">近 5 个整点小时</option>
                                        <option value="today">今日</option>
                                        <option value="week">本周</option>
                                        <option value="month">本月</option>
                                      </select>
                                      <select
                                        value={editRuleMetric}
                                        onChange={(e) => setEditRuleMetric(e.target.value as QuotaRuleMetric)}
                                        className="panel-input h-8 px-2 text-[12px]"
                                      >
                                        <option value="total_tokens">总 Tokens</option>
                                        <option value="weighted_usage">加权 Tokens</option>
                                      </select>
                                    </div>
                                  </div>
                                  <div className="flex flex-wrap items-center gap-2">
                                    <input
                                      type="text"
                                      value={editRuleLimitText}
                                      onChange={(e) => setEditRuleLimitText(e.target.value)}
                                      placeholder="上限如 50M"
                                      className="panel-input w-28 h-8 px-2.5 text-[12px] tabular-nums"
                                    />
                                    <div className="flex items-center gap-1 text-[11px] text-[var(--muted)]">
                                      <span>预警</span>
                                      <input
                                        type="number"
                                        min="1"
                                        max="100"
                                        step="1"
                                        value={editRuleWarnPct}
                                        onChange={(e) => setEditRuleWarnPct(e.target.value)}
                                        className="panel-input w-14 h-8 px-1.5 text-[12px] tabular-nums"
                                      />
                                      <span>%</span>
                                    </div>
                                    <select
                                      value={editRuleAction}
                                      onChange={(e) => setEditRuleAction(e.target.value as QuotaRuleAction)}
                                      className="panel-input h-8 px-2 text-[12px]"
                                    >
                                      <option value="warn">仅预警</option>
                                      <option value="block">超额本机拦截</option>
                                    </select>
                                    <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--secondary)] cursor-pointer">
                                      <input
                                        type="checkbox"
                                        checked={editRuleEnabled}
                                        onChange={(e) => setEditRuleEnabled(e.target.checked)}
                                      />
                                      启用
                                    </label>
                                    <div className="flex items-center gap-1.5 ml-auto">
                                      <button
                                        type="submit"
                                        className="press h-7 px-2.5 rounded-md bg-[var(--fg)] text-[var(--bg)] text-[11.5px] font-medium inline-flex items-center gap-1 cursor-pointer"
                                      >
                                        <Check className="w-3.5 h-3.5" />
                                        保存
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => setEditingRuleId(null)}
                                        className="h-7 px-2 rounded-md border border-[var(--line)] text-[11.5px] text-[var(--secondary)] inline-flex items-center gap-1 cursor-pointer"
                                      >
                                        <X className="w-3.5 h-3.5" />
                                        取消
                                      </button>
                                    </div>
                                  </div>
                                </form>
                              )}
                            <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                              <div
                                className="h-full rounded-full"
                                style={{ width: `${pct}%`, backgroundColor: barColor }}
                              />
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              ) : (
                /* ================= TAB 6: SETTINGS & TOKENS ================= */
                <div className="space-y-5 text-[12.5px]">
                  <form onSubmit={handleSaveSettings} className="space-y-4">
                    <div className="space-y-1.5">
                      <label className="block text-[var(--secondary)] font-medium">面板名称</label>
                      <input
                        type="text"
                        value={groupName}
                        onChange={(e) => setGroupName(e.target.value)}
                        className="panel-input w-full h-9 px-3"
                      />
                    </div>

                    <div className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-3">
                      <div className="font-medium text-[var(--fg)]">
                        全局兜底月费 AA（若已在「主账号池」单独配置月费，则自动优先按池核算）
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                        <div>
                          <label className="block text-[12px] text-[var(--muted)] mb-1">套餐月费</label>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            placeholder="如 250"
                            value={monthlyCost}
                            onChange={(e) => setMonthlyCost(e.target.value)}
                            className="panel-input w-full h-9 px-3 tabular-nums"
                          />
                        </div>
                        <div>
                          <label className="block text-[12px] text-[var(--muted)] mb-1">币种</label>
                          <select
                            value={costCurrency}
                            onChange={(e) => setCostCurrency(e.target.value as CostCurrency)}
                            className="panel-input w-full h-9 px-2.5"
                          >
                            <option value="USD">USD ($)</option>
                            <option value="CNY">CNY (¥)</option>
                          </select>
                        </div>
                        <div>
                          <label className="block text-[12px] text-[var(--muted)] mb-1">分摊口径</label>
                          <select
                            value={costSplitMode}
                            onChange={(e) => setCostSplitMode(e.target.value as CostSplitMode)}
                            className="panel-input w-full h-9 px-2.5"
                          >
                            <option value="total_tokens">按总 Token 占比</option>
                            <option value="weighted_usage">按加权消耗 (1:4:0.1)</option>
                          </select>
                        </div>
                      </div>
                    </div>

                    <div className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-3">
                      <div className="font-medium text-[var(--fg)]">全局用量警戒线（Token，留空不启用）</div>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                        <input
                          type="number"
                          min="0"
                          placeholder="单人日警戒"
                          value={dailyLimit}
                          onChange={(e) => setDailyLimit(e.target.value)}
                          className="panel-input w-full h-9 px-3 tabular-nums"
                        />
                        <input
                          type="number"
                          min="0"
                          placeholder="单人月警戒"
                          value={monthlyLimit}
                          onChange={(e) => setMonthlyLimit(e.target.value)}
                          className="panel-input w-full h-9 px-3 tabular-nums"
                        />
                        <input
                          type="number"
                          min="0"
                          placeholder="全组月警戒"
                          value={groupMonthlyLimit}
                          onChange={(e) => setGroupMonthlyLimit(e.target.value)}
                          className="panel-input w-full h-9 px-3 tabular-nums"
                        />
                      </div>
                    </div>

                    <div className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-3">
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
                        <div>
                          <label className="block text-[12px] text-[var(--muted)] mb-1">在线判定窗口（分钟）</label>
                          <input
                            type="number"
                            min="1"
                            max="1440"
                            value={onlineMinutes}
                            onChange={(e) => setOnlineMinutes(e.target.value)}
                            className="panel-input w-full h-9 px-3 tabular-nums"
                          />
                        </div>
                        <label className="flex items-center gap-2.5 pt-4 cursor-pointer select-none">
                          <input
                            type="checkbox"
                            checked={exposeGroupToken}
                            onChange={(e) => setExposeGroupToken(e.target.checked)}
                            className="accent-[var(--accent)] w-4 h-4"
                          />
                          <span className="text-[12px] text-[var(--secondary)]">允许在「接入指引」展示通用 Token</span>
                        </label>
                      </div>

                      <div className="pt-2 border-t border-[var(--separator)] grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                        <input
                          type="password"
                          value={newViewerPw}
                          onChange={(e) => setNewViewerPw(e.target.value)}
                          placeholder="修改查看密码（至少 4 位，留空不改）"
                          className="panel-input w-full h-9 px-3"
                        />
                        <input
                          type="password"
                          value={newAdminPw}
                          onChange={(e) => setNewAdminPw(e.target.value)}
                          placeholder="修改管理员密码（至少 6 位，留空不改）"
                          className="panel-input w-full h-9 px-3"
                        />
                      </div>
                    </div>

                    <button
                      type="submit"
                      className="press h-9 px-4 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] font-medium cursor-pointer"
                    >
                      保存全局设置
                    </button>
                  </form>

                  {/* Group Token */}
                  {tokensData && (
                    <div className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-[var(--fg)]">全组通用推送 Token</span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setRevealGroupTok((v) => !v)}
                            className="h-7 px-2 rounded-md border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--muted)] inline-flex items-center gap-1 cursor-pointer"
                          >
                            {revealGroupTok ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
                          </button>
                          <button
                            type="button"
                            onClick={() => copyText('group', tokensData.group_token)}
                            className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[12px] inline-flex items-center gap-1 cursor-pointer"
                          >
                            {copiedKey === 'group' ? <Check className="w-3 h-3 text-[var(--green)]" /> : <Copy className="w-3 h-3" />}
                            复制
                          </button>
                          <button
                            type="button"
                            onClick={handleRotateGroupToken}
                            className="h-7 px-2.5 rounded-md border border-[var(--amber)]/40 bg-[var(--amber-soft)] text-[var(--amber)] text-[12px] inline-flex items-center gap-1 cursor-pointer"
                          >
                            <RefreshCw className="w-3 h-3" />
                            轮换
                          </button>
                        </div>
                      </div>
                      <code className="block font-mono text-[12px] bg-[var(--card)] border border-[var(--line)] rounded-lg px-3 py-2 break-all">
                        {revealGroupTok ? tokensData.group_token : tokensData.group_token_preview}
                      </code>
                    </div>
                  )}

                  {/* Per-User Tokens */}
                  <div className="rounded-[14px] bg-[var(--bg-tint)] p-4 space-y-3">
                    <div>
                      <div className="font-medium text-[var(--fg)]">使用人专属推送 Token（推荐：导入后多台设备自动归人）</div>
                      <p className="text-[11px] text-[var(--faint)] mt-0.5">
                        发给某位使用人的专属 Token，他名下所有 Mac / Linux 设备上报都会自动归属到他本人，无论各机登录的是哪个 Google 账号
                      </p>
                    </div>

                    {freshToken && (
                      <div className="p-3 rounded-lg bg-[var(--green-soft)] border border-[var(--green)]/30 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-[var(--green)] font-medium">
                          <span>新建成功：{freshToken.name}（明文仅展示这一次）</span>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => copyText('fresh-cli', freshToken.linux_import_command)}
                              title="复制完整导入命令，可直接粘贴到 Linux / SSH 终端回车执行，也可粘贴到 macOS 一键导入"
                              className="press px-2.5 py-0.5 rounded bg-[var(--fg)] text-[var(--bg)] text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer hover:opacity-92 transition-opacity"
                            >
                              {copiedKey === 'fresh-cli' ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                              复制导入命令
                            </button>
                            <button
                              type="button"
                              onClick={() => copyText('fresh-uri', freshToken.import_uri)}
                              title="仅用于 macOS 浏览器唤起或设置页粘贴，不能直接在终端执行"
                              className="px-2 py-0.5 rounded bg-[var(--card)] text-[var(--fg)] text-[11px] inline-flex items-center gap-1 cursor-pointer"
                            >
                              {copiedKey === 'fresh-uri' ? <Check className="w-3 h-3 text-[var(--green)]" /> : <Copy className="w-3 h-3" />}
                              仅协议链接
                            </button>
                            <button
                              type="button"
                              onClick={() => copyText('fresh', freshToken.token)}
                              className="px-2 py-0.5 rounded bg-[var(--card)] text-[var(--fg)] text-[11px] inline-flex items-center gap-1 cursor-pointer"
                            >
                              {copiedKey === 'fresh' ? <Check className="w-3 h-3 text-[var(--green)]" /> : <Copy className="w-3 h-3" />}
                              仅 Token
                            </button>
                          </div>
                        </div>
                        <pre className="block font-mono text-[12px] bg-[var(--card)] rounded px-2.5 py-1.5 overflow-x-auto whitespace-pre-wrap break-all select-all text-[var(--fg)]">
                          {freshToken.linux_import_command}
                        </pre>
                        <div className="text-[11px] text-[var(--secondary)] space-y-0.5">
                          <div>复制上方命令可直接粘贴到 Linux / SSH 终端回车执行，也可粘贴到 macOS 设置页「一键导入」。</div>
                          <div className="text-[var(--faint)] font-mono break-all">Token: {freshToken.token}</div>
                        </div>
                      </div>
                    )}

                    <form onSubmit={handleCreateToken} className="flex flex-wrap gap-2">
                      <input
                        type="text"
                        placeholder="密钥备注，如 张三专属"
                        value={newTokenName}
                        onChange={(e) => setNewTokenName(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px] flex-1 min-w-[140px]"
                      />
                      <select
                        value={newTokenUserId}
                        onChange={(e) => setNewTokenUserId(e.target.value)}
                        className="panel-input h-8 px-2 text-[12px] min-w-[140px]"
                      >
                        <option value="">不绑定固定使用人</option>
                        {users.map((u) => (
                          <option key={u.id} value={u.id}>
                            绑定使用人：{u.name}
                          </option>
                        ))}
                      </select>
                      <button
                        type="submit"
                        disabled={!newTokenName.trim()}
                        className="press h-8 px-3 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-40 cursor-pointer"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        生成
                      </button>
                    </form>

                    {tokensData && tokensData.tokens.length > 0 && (
                      <div className="divide-y divide-[var(--separator)] rounded-lg border border-[var(--separator)] bg-[var(--card)]">
                        {tokensData.tokens.map((tok) => (
                          <div
                            key={tok.id}
                            className="px-3 py-2.5 flex items-center justify-between gap-2 text-[12px]"
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <span className="font-medium truncate">{tok.name}</span>
                                <code className="text-[11px] text-[var(--faint)]">{tok.token_prefix}</code>
                                {tok.revoked_at && (
                                  <span className="px-1.5 py-0.5 rounded bg-[var(--red-soft)] text-[var(--red)] text-[11px]">
                                    已吊销
                                  </span>
                                )}
                              </div>
                              <p className="text-[11px] text-[var(--faint)]">
                                {tok.bound_user_name ? `自动归属 ${tok.bound_user_name} · ` : ''}
                                最近使用：{tok.last_used_at ? relativeTime(tok.last_used_at) : '尚未使用'}
                              </p>
                            </div>
                            {!tok.revoked_at && (
                              <button
                                type="button"
                                onClick={() => handleRevokeToken(tok.id, tok.name)}
                                className="h-7 px-2.5 rounded-md border border-[var(--line)] hover:border-[var(--red)] text-[12px] text-[var(--muted)] hover:text-[var(--red)] cursor-pointer shrink-0"
                              >
                                吊销
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Audit Events */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <h4 className="font-medium text-[var(--secondary)]">最近推送接收日志</h4>
                      <button
                        type="button"
                        onClick={loadAllAdminData}
                        className="text-[12px] text-[var(--accent)] hover:underline cursor-pointer"
                      >
                        刷新日志
                      </button>
                    </div>
                    {events.length === 0 ? (
                      <div className="text-[12px] text-[var(--faint)] py-4 text-center">暂无推送记录</div>
                    ) : (
                      <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)] max-h-[240px] overflow-y-auto">
                        {events.map((ev) => (
                          <div
                            key={ev.event_id}
                            className="px-3.5 py-2 flex items-center justify-between gap-2 text-[12px] tabular-nums"
                          >
                            <div className="min-w-0 truncate">
                              <span className="font-medium text-[var(--fg)]">{ev.device_name}</span>
                              {ev.user_name && <span className="text-[var(--secondary)]"> · {ev.user_name}</span>}
                              {ev.account_email && <span className="text-[var(--muted)]"> · {ev.account_email}</span>}
                              <span className="text-[var(--faint)]"> · {ev.trigger}</span>
                            </div>
                            <span className="text-[var(--faint)] shrink-0">{relativeTime(ev.received_at)}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </>
        )}
    </OverlayShell>
  );
}
