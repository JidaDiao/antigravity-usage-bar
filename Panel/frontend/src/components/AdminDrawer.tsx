import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  Activity,
  Check,
  Copy,
  Eye,
  EyeOff,
  GitMerge,
  KeyRound,
  Lock,
  Plus,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Trash2,
  Users,
  X,
} from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type {
  AdminDeviceItem,
  AdminMemberItem,
  AdminSettings,
  AdminTokensResponse,
  CostCurrency,
  CostSplitMode,
  IngestEventItem,
  Role,
} from '../types/api';
import { MEMBER_COLOR_TOKENS, memberColorVar, relativeTime } from '../lib/format';

type AdminTab = 'settings' | 'members' | 'devices' | 'tokens';

interface AdminDrawerProps {
  open: boolean;
  role: Role;
  onClose: () => void;
  onElevated: () => void;
  onDataChanged: () => void;
}

export function AdminDrawer({
  open,
  role,
  onClose,
  onElevated,
  onDataChanged,
}: AdminDrawerProps) {
  const [tab, setTab] = useState<AdminTab>('settings');
  const [adminPassword, setAdminPassword] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);
  const [authLoading, setAuthLoading] = useState(false);

  const [settings, setSettings] = useState<AdminSettings | null>(null);
  const [members, setMembers] = useState<AdminMemberItem[]>([]);
  const [devices, setDevices] = useState<AdminDeviceItem[]>([]);
  const [tokensData, setTokensData] = useState<AdminTokensResponse | null>(null);
  const [events, setEvents] = useState<IngestEventItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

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

  // Member edit & merge drafts
  const [editingMemberId, setEditingMemberId] = useState<number | null>(null);
  const [editCustomName, setEditCustomName] = useState('');
  const [editColor, setEditColor] = useState('indigo');
  const [editDailyLimit, setEditDailyLimit] = useState('');
  const [editMonthlyLimit, setEditMonthlyLimit] = useState('');
  const [mergeSourceId, setMergeSourceId] = useState<string>('');
  const [mergeTargetId, setMergeTargetId] = useState<string>('');

  // Token creation drafts
  const [newTokenName, setNewTokenName] = useState('');
  const [newTokenMemberId, setNewTokenMemberId] = useState<string>('');
  const [freshToken, setFreshToken] = useState<{
    name: string;
    token: string;
    import_uri: string;
    linux_import_command: string;
  } | null>(null);
  const [revealGroupTok, setRevealGroupTok] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const flash = (kind: 'ok' | 'err', text: string) => {
    setNotice({ kind, text });
    window.setTimeout(() => {
      setNotice((curr) => (curr?.text === text ? null : curr));
    }, 3500);
  };

  const copyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((k) => (k === key ? null : k)), 1800);
    } catch {
      // ignore
    }
  };

  const loadAllAdminData = useCallback(async () => {
    setLoading(true);
    try {
      const [s, m, d, t, e] = await Promise.all([
        api.getAdminSettings(),
        api.getAdminMembers(),
        api.getAdminDevices(),
        api.getAdminTokens(),
        api.getAdminEvents(40),
      ]);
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
      setMembers(m.members);
      setDevices(d.devices);
      setTokensData(t);
      setEvents(e.events);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '加载管理数据失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open && role === 'admin') {
      loadAllAdminData();
    }
  }, [open, role, loadAllAdminData]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const handleElevate = async (e: FormEvent) => {
    e.preventDefault();
    if (!adminPassword.trim()) return;
    setAuthLoading(true);
    setAuthError(null);
    try {
      await api.login(adminPassword.trim(), true);
      setAdminPassword('');
      onElevated();
    } catch (err) {
      setAuthError(err instanceof ApiError ? err.message : '管理员验证失败');
    } finally {
      setAuthLoading(false);
    }
  };

  const handleSaveSettings = async (e: FormEvent) => {
    e.preventDefault();
    const payload: Record<string, unknown> = {
      group_name: groupName.trim() || 'Antigravity 拼车看板',
      cost_currency: costCurrency,
      cost_split_mode: costSplitMode,
      online_threshold_minutes: Math.max(1, Number(onlineMinutes) || 15),
      expose_group_token_to_viewers: exposeGroupToken,
    };

    if (monthlyCost.trim() === '') {
      payload.clear_monthly_plan_cost = true;
    } else {
      const parsed = Number(monthlyCost);
      if (Number.isNaN(parsed) || parsed < 0) {
        flash('err', '套餐月费必须是大于等于 0 的数字');
        return;
      }
      payload.monthly_plan_cost = parsed;
    }

    const applyIntField = (raw: string, key: string, clearKey: string) => {
      if (raw.trim() === '') {
        payload[clearKey] = true;
        return true;
      }
      const parsed = Number(raw);
      if (!Number.isInteger(parsed) || parsed < 0) {
        flash('err', '警戒阈值必须是非负整数（单位：Token）');
        return false;
      }
      payload[key] = parsed;
      return true;
    };

    if (!applyIntField(dailyLimit, 'daily_member_token_limit', 'clear_daily_member_token_limit')) return;
    if (!applyIntField(monthlyLimit, 'monthly_member_token_limit', 'clear_monthly_member_token_limit')) return;
    if (!applyIntField(groupMonthlyLimit, 'group_monthly_token_limit', 'clear_group_monthly_token_limit')) return;

    if (newViewerPw.trim()) {
      if (newViewerPw.trim().length < 4) {
        flash('err', '查看密码至少 4 位');
        return;
      }
      payload.new_viewer_password = newViewerPw.trim();
    }
    if (newAdminPw.trim()) {
      if (newAdminPw.trim().length < 6) {
        flash('err', '管理员密码至少 6 位');
        return;
      }
      payload.new_admin_password = newAdminPw.trim();
    }

    try {
      const updated = await api.updateAdminSettings(payload);
      setSettings(updated);
      setNewViewerPw('');
      setNewAdminPw('');
      flash('ok', '拼车设置已保存');
      onDataChanged();
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '保存失败');
    }
  };

  const startEditMember = (m: AdminMemberItem) => {
    setEditingMemberId(m.id);
    setEditCustomName(m.custom_name ?? '');
    setEditColor(m.color);
    setEditDailyLimit(m.daily_token_limit !== null ? String(m.daily_token_limit) : '');
    setEditMonthlyLimit(m.monthly_token_limit !== null ? String(m.monthly_token_limit) : '');
  };

  const saveEditMember = async (memberId: number) => {
    const payload: Record<string, unknown> = { color: editColor };
    if (editCustomName.trim() === '') {
      payload.clear_custom_name = true;
    } else {
      payload.custom_name = editCustomName.trim();
    }
    if (editDailyLimit.trim() === '') {
      payload.clear_daily_token_limit = true;
    } else {
      const parsed = Number(editDailyLimit);
      if (!Number.isInteger(parsed) || parsed < 0) {
        flash('err', '单人日配额必须为非负整数');
        return;
      }
      payload.daily_token_limit = parsed;
    }
    if (editMonthlyLimit.trim() === '') {
      payload.clear_monthly_token_limit = true;
    } else {
      const parsed = Number(editMonthlyLimit);
      if (!Number.isInteger(parsed) || parsed < 0) {
        flash('err', '单人月配额必须为非负整数');
        return;
      }
      payload.monthly_token_limit = parsed;
    }

    try {
      await api.updateAdminMember(memberId, payload);
      setEditingMemberId(null);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '成员信息已更新');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '更新成员失败');
    }
  };

  const toggleHideMember = async (m: AdminMemberItem) => {
    try {
      await api.updateAdminMember(m.id, { is_hidden: !m.is_hidden });
      await loadAllAdminData();
      onDataChanged();
      flash('ok', m.is_hidden ? `已恢复显示 ${m.name}` : `已隐藏 ${m.name}`);
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '操作失败');
    }
  };

  const handleMergeMembers = async () => {
    const src = Number(mergeSourceId);
    const dst = Number(mergeTargetId);
    if (!src || !dst || src === dst) {
      flash('err', '请选择两个不同的成员进行合并');
      return;
    }
    try {
      await api.mergeAdminMembers(src, dst);
      setMergeSourceId('');
      setMergeTargetId('');
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '已完成成员合并，历史用量已自动归入目标成员');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '合并失败');
    }
  };

  const handleRebindDevice = async (deviceId: string, nextMemberId: number) => {
    try {
      await api.rebindAdminDevice(deviceId, nextMemberId);
      await loadAllAdminData();
      onDataChanged();
      flash('ok', '已更新设备归属成员');
    } catch (err) {
      flash('err', err instanceof ApiError ? err.message : '改绑设备失败');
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
        newTokenMemberId ? Number(newTokenMemberId) : null
      );
      setFreshToken({
        name: created.name,
        token: created.token,
        import_uri: created.import_uri,
        linux_import_command: created.linux_import_command,
      });
      setNewTokenName('');
      setNewTokenMemberId('');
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

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="fixed inset-0 bg-black/45 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        className="relative z-10 w-full max-w-[640px] h-full bg-[var(--card)] border-l border-[var(--line)] flex flex-col overflow-hidden"
        style={{ boxShadow: 'var(--shadow-drawer)' }}
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between gap-3 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="h-8 w-8 rounded-lg bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
              <ShieldCheck className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-[15px] font-semibold">车主管理控制台</h3>
              <p className="text-[11.5px] text-[var(--muted)]">
                管理拼车月费分摊、警戒线、成员合并、退役设备与推送密钥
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
                  当前为普通成员查看权限。验证管理员密码后可查看完整邮箱并修改拼车配置。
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
                disabled={authLoading || !adminPassword.trim()}
                className="w-full h-10 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[13px] font-medium disabled:opacity-45 cursor-pointer"
              >
                {authLoading ? '验证中…' : '解锁管理权限'}
              </button>
            </form>
          </div>
        ) : (
          <>
            {/* Admin Tabs */}
            <div className="px-5 pt-3 pb-2 border-b border-[var(--separator)] flex flex-wrap items-center gap-1.5 shrink-0">
              {(
                [
                  { id: 'settings', label: '拼车设置', icon: Settings2 },
                  { id: 'members', label: `成员 (${members.length})`, icon: Users },
                  { id: 'devices', label: `设备 (${devices.length})`, icon: Activity },
                  { id: 'tokens', label: '密钥与日志', icon: KeyRound },
                ] as const
              ).map((t) => {
                const Icon = t.icon;
                const active = tab === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setTab(t.id)}
                    className={`px-3 py-1.5 rounded-lg text-[12px] inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                      active
                        ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                        : 'text-[var(--muted)] hover:text-[var(--fg)] hover:bg-[var(--hover)]'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    {t.label}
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
              ) : tab === 'settings' ? (
                <form onSubmit={handleSaveSettings} className="space-y-4 text-[12.5px]">
                  <div className="space-y-1.5">
                    <label className="block text-[var(--secondary)] font-medium">面板名称</label>
                    <input
                      type="text"
                      value={groupName}
                      onChange={(e) => setGroupName(e.target.value)}
                      className="panel-input w-full h-9 px-3"
                    />
                  </div>

                  {/* Cost Split Settings */}
                  <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/50 p-4 space-y-3">
                    <div className="font-medium text-[var(--fg)]">月费 AA 参考分摊（留空则隐藏金额列）</div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">套餐月费</label>
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          placeholder="如 200"
                          value={monthlyCost}
                          onChange={(e) => setMonthlyCost(e.target.value)}
                          className="panel-input w-full h-9 px-3 tabular-nums"
                        />
                      </div>
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">币种</label>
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
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">分摊口径</label>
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

                  {/* Quota Thresholds */}
                  <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/50 p-4 space-y-3">
                    <div className="font-medium text-[var(--fg)]">
                      用量警戒线（单位：Token，留空不启用；≥80% 预警，≥100% 标红）
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">单人日警戒线</label>
                        <input
                          type="number"
                          min="0"
                          placeholder="如 50000000"
                          value={dailyLimit}
                          onChange={(e) => setDailyLimit(e.target.value)}
                          className="panel-input w-full h-9 px-3 tabular-nums"
                        />
                      </div>
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">单人月警戒线</label>
                        <input
                          type="number"
                          min="0"
                          placeholder="如 500000000"
                          value={monthlyLimit}
                          onChange={(e) => setMonthlyLimit(e.target.value)}
                          className="panel-input w-full h-9 px-3 tabular-nums"
                        />
                      </div>
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">全组月警戒线</label>
                        <input
                          type="number"
                          min="0"
                          placeholder="如 2000000000"
                          value={groupMonthlyLimit}
                          onChange={(e) => setGroupMonthlyLimit(e.target.value)}
                          className="panel-input w-full h-9 px-3 tabular-nums"
                        />
                      </div>
                    </div>
                  </div>

                  {/* Operational & Security */}
                  <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/50 p-4 space-y-3">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">
                          在线判定窗口（分钟）
                        </label>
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
                        <span className="text-[12px] text-[var(--secondary)]">
                          允许车友在「接入指引」看到通用 Token
                        </span>
                      </label>
                    </div>

                    <div className="pt-2 border-t border-[var(--separator)] grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">
                          修改查看密码（留空不改）
                        </label>
                        <input
                          type="password"
                          value={newViewerPw}
                          onChange={(e) => setNewViewerPw(e.target.value)}
                          placeholder="至少 4 位"
                          className="panel-input w-full h-9 px-3"
                        />
                      </div>
                      <div>
                        <label className="block text-[11.5px] text-[var(--muted)] mb-1">
                          修改管理员密码（留空不改）
                        </label>
                        <input
                          type="password"
                          value={newAdminPw}
                          onChange={(e) => setNewAdminPw(e.target.value)}
                          placeholder="至少 6 位"
                          className="panel-input w-full h-9 px-3"
                        />
                      </div>
                    </div>
                  </div>

                  <button
                    type="submit"
                    className="h-9 px-4 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] font-medium hover:opacity-92 transition-opacity cursor-pointer"
                  >
                    保存设置
                  </button>
                </form>
              ) : tab === 'members' ? (
                <div className="space-y-4 text-[12.5px]">
                  {/* Merge Members Tool */}
                  {members.length >= 2 && (
                    <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/50 p-3.5 space-y-2.5">
                      <div className="flex items-center gap-1.5 font-medium text-[var(--fg)]">
                        <GitMerge className="w-3.5 h-3.5 text-[var(--accent)]" />
                        合并成员（例如把无邮箱临时设备归入对应车友）
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <select
                          value={mergeSourceId}
                          onChange={(e) => setMergeSourceId(e.target.value)}
                          className="panel-input h-8 px-2 text-[12px] flex-1 min-w-[140px]"
                        >
                          <option value="">选择源成员（将被合并）</option>
                          {members.map((m) => (
                            <option key={m.id} value={m.id}>
                              {m.name} ({m.email ?? '无邮箱'})
                            </option>
                          ))}
                        </select>
                        <span className="text-[var(--faint)]">→</span>
                        <select
                          value={mergeTargetId}
                          onChange={(e) => setMergeTargetId(e.target.value)}
                          className="panel-input h-8 px-2 text-[12px] flex-1 min-w-[140px]"
                        >
                          <option value="">选择目标成员（保留）</option>
                          {members.map((m) => (
                            <option key={m.id} value={m.id}>
                              {m.name} ({m.email ?? '无邮箱'})
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          onClick={handleMergeMembers}
                          className="h-8 px-3 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] font-medium cursor-pointer"
                        >
                          执行合并
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Member Rows */}
                  <div className="space-y-2.5">
                    {members.map((m) => {
                      const isEditing = editingMemberId === m.id;
                      return (
                        <div
                          key={m.id}
                          className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/40 p-3.5 space-y-2.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2.5 min-w-0">
                              <span
                                className="w-3 h-3 rounded-full shrink-0"
                                style={{ backgroundColor: memberColorVar(m.color) }}
                              />
                              <div className="min-w-0">
                                <div className="flex items-center gap-1.5">
                                  <span className="font-medium text-[var(--fg)] truncate">{m.name}</span>
                                  {m.is_hidden && (
                                    <span className="px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[10.5px] text-[var(--faint)]">
                                      已隐藏
                                    </span>
                                  )}
                                </div>
                                <p className="text-[11px] text-[var(--faint)] truncate">
                                  {m.email ?? m.fallback_key ?? '未绑定邮箱'} · {m.device_count} 台设备
                                </p>
                              </div>
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <button
                                type="button"
                                onClick={() => (isEditing ? setEditingMemberId(null) : startEditMember(m))}
                                className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[11.5px] text-[var(--secondary)] hover:text-[var(--fg)] cursor-pointer"
                              >
                                {isEditing ? '取消' : '编辑'}
                              </button>
                              <button
                                type="button"
                                onClick={() => toggleHideMember(m)}
                                className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[11.5px] text-[var(--muted)] hover:text-[var(--fg)] cursor-pointer"
                              >
                                {m.is_hidden ? '恢复' : '隐藏'}
                              </button>
                            </div>
                          </div>

                          {isEditing && (
                            <div className="pt-2.5 border-t border-[var(--separator)] space-y-3">
                              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                                <div>
                                  <label className="block text-[11px] text-[var(--muted)] mb-1">
                                    自定义昵称（留空恢复默认）
                                  </label>
                                  <input
                                    type="text"
                                    value={editCustomName}
                                    onChange={(e) => setEditCustomName(e.target.value)}
                                    className="panel-input w-full h-8 px-2.5 text-[12px]"
                                  />
                                </div>
                                <div>
                                  <label className="block text-[11px] text-[var(--muted)] mb-1">
                                    图表示色
                                  </label>
                                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                                    {MEMBER_COLOR_TOKENS.map((c) => (
                                      <button
                                        key={c}
                                        type="button"
                                        onClick={() => setEditColor(c)}
                                        className={`w-5 h-5 rounded-full cursor-pointer transition-transform ${
                                          editColor === c ? 'ring-2 ring-[var(--fg)] scale-110' : 'opacity-75 hover:opacity-100'
                                        }`}
                                        style={{ backgroundColor: memberColorVar(c) }}
                                        aria-label={c}
                                      />
                                    ))}
                                  </div>
                                </div>
                              </div>
                              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                                <div>
                                  <label className="block text-[11px] text-[var(--muted)] mb-1">
                                    专属日配额覆盖（Token）
                                  </label>
                                  <input
                                    type="number"
                                    min="0"
                                    placeholder="留空沿用全局"
                                    value={editDailyLimit}
                                    onChange={(e) => setEditDailyLimit(e.target.value)}
                                    className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                                  />
                                </div>
                                <div>
                                  <label className="block text-[11px] text-[var(--muted)] mb-1">
                                    专属月配额覆盖（Token）
                                  </label>
                                  <input
                                    type="number"
                                    min="0"
                                    placeholder="留空沿用全局"
                                    value={editMonthlyLimit}
                                    onChange={(e) => setEditMonthlyLimit(e.target.value)}
                                    className="panel-input w-full h-8 px-2.5 text-[12px] tabular-nums"
                                  />
                                </div>
                              </div>
                              <button
                                type="button"
                                onClick={() => saveEditMember(m.id)}
                                className="h-8 px-3.5 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] font-medium cursor-pointer"
                              >
                                保存成员修改
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : tab === 'devices' ? (
                <div className="space-y-2.5 text-[12.5px]">
                  {devices.length === 0 ? (
                    <div className="py-10 text-center text-[var(--faint)]">暂无设备记录</div>
                  ) : (
                    devices.map((dev) => (
                      <div
                        key={dev.device_id}
                        className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/45 p-3.5 space-y-2.5"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={`w-2 h-2 rounded-full ${
                                  dev.is_online ? 'bg-[var(--green)]' : 'bg-[var(--faint)]'
                                }`}
                              />
                              <span className="font-medium text-[var(--fg)] truncate">{dev.display_name}</span>
                              <span className="text-[10.5px] uppercase px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[var(--muted)]">
                                {dev.platform}
                              </span>
                            </div>
                            <p className="text-[11px] text-[var(--faint)] truncate">
                              {dev.hostname} · {dev.account_email ?? '无邮箱'} · 最近上报{' '}
                              {relativeTime(dev.last_received_at)}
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
                        <div className="flex items-center gap-2 pt-1.5 border-t border-[var(--separator)]">
                          <span className="text-[11.5px] text-[var(--muted)] shrink-0">归属成员：</span>
                          <select
                            value={dev.member_id}
                            onChange={(e) => handleRebindDevice(dev.device_id, Number(e.target.value))}
                            className="panel-input h-7 px-2 text-[12px] flex-1"
                          >
                            {members.map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.name} {m.email ? `(${m.email})` : ''}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              ) : (
                <div className="space-y-5 text-[12.5px]">
                  {/* Group Token */}
                  {tokensData && (
                    <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/50 p-4 space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-[var(--fg)]">全组通用推送 Token</span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setRevealGroupTok((v) => !v)}
                            className="h-7 px-2 rounded-md border border-[var(--line)] bg-[var(--card)] text-[11.5px] text-[var(--muted)] inline-flex items-center gap-1 cursor-pointer"
                          >
                            {revealGroupTok ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
                          </button>
                          <button
                            type="button"
                            onClick={() => copyText('group', tokensData.group_token)}
                            className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] text-[11.5px] inline-flex items-center gap-1 cursor-pointer"
                          >
                            {copiedKey === 'group' ? (
                              <Check className="w-3 h-3 text-[var(--green)]" />
                            ) : (
                              <Copy className="w-3 h-3" />
                            )}
                            复制
                          </button>
                          <button
                            type="button"
                            onClick={handleRotateGroupToken}
                            className="h-7 px-2.5 rounded-md border border-[var(--amber)]/40 bg-[var(--amber-soft)] text-[var(--amber)] text-[11.5px] inline-flex items-center gap-1 cursor-pointer"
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

                  {/* Per-Member Tokens */}
                  <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/50 p-4 space-y-3">
                    <div className="font-medium text-[var(--fg)]">成员专属推送 Token（可单独吊销）</div>

                    {freshToken && (
                      <div className="p-3 rounded-lg bg-[var(--green-soft)] border border-[var(--green)]/30 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-[var(--green)] font-medium">
                          <span>新建成功：{freshToken.name}（明文仅展示这一次）</span>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => copyText('fresh-uri', freshToken.import_uri)}
                              className="px-2 py-0.5 rounded bg-[var(--card)] text-[var(--fg)] text-[11px] inline-flex items-center gap-1 cursor-pointer"
                            >
                              {copiedKey === 'fresh-uri' ? <Check className="w-3 h-3 text-[var(--green)]" /> : <Copy className="w-3 h-3" />}
                              复制导入链接
                            </button>
                            <button
                              type="button"
                              onClick={() => copyText('fresh-cli', freshToken.linux_import_command)}
                              className="px-2 py-0.5 rounded bg-[var(--card)] text-[var(--fg)] text-[11px] inline-flex items-center gap-1 cursor-pointer"
                            >
                              {copiedKey === 'fresh-cli' ? <Check className="w-3 h-3 text-[var(--green)]" /> : <Copy className="w-3 h-3" />}
                              Linux 导入命令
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
                        <code className="block font-mono text-[11.5px] bg-[var(--card)] rounded px-2.5 py-1.5 break-all text-[var(--fg)]">
                          {freshToken.token}
                        </code>
                      </div>
                    )}

                    <form onSubmit={handleCreateToken} className="flex flex-wrap gap-2">
                      <input
                        type="text"
                        placeholder="密钥备注，如 小明专属"
                        value={newTokenName}
                        onChange={(e) => setNewTokenName(e.target.value)}
                        className="panel-input h-8 px-2.5 text-[12px] flex-1 min-w-[140px]"
                      />
                      <select
                        value={newTokenMemberId}
                        onChange={(e) => setNewTokenMemberId(e.target.value)}
                        className="panel-input h-8 px-2 text-[12px] min-w-[140px]"
                      >
                        <option value="">不绑定固定成员</option>
                        {members.map((m) => (
                          <option key={m.id} value={m.id}>
                            绑定：{m.name}
                          </option>
                        ))}
                      </select>
                      <button
                        type="submit"
                        disabled={!newTokenName.trim()}
                        className="h-8 px-3 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] font-medium inline-flex items-center gap-1 disabled:opacity-40 cursor-pointer"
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
                                  <span className="px-1.5 py-0.5 rounded bg-[var(--red-soft)] text-[var(--red)] text-[10px]">
                                    已吊销
                                  </span>
                                )}
                              </div>
                              <p className="text-[11px] text-[var(--faint)]">
                                {tok.bound_member_name ? `绑定 ${tok.bound_member_name} · ` : ''}
                                最近使用：{tok.last_used_at ? relativeTime(tok.last_used_at) : '尚未使用'}
                              </p>
                            </div>
                            {!tok.revoked_at && (
                              <button
                                type="button"
                                onClick={() => handleRevokeToken(tok.id, tok.name)}
                                className="h-7 px-2.5 rounded-md border border-[var(--line)] hover:border-[var(--red)] text-[11.5px] text-[var(--muted)] hover:text-[var(--red)] cursor-pointer shrink-0"
                              >
                                吊销
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Recent Ingest Audit Events */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <h4 className="font-medium text-[var(--secondary)]">最近推送接收日志</h4>
                      <button
                        type="button"
                        onClick={loadAllAdminData}
                        className="text-[11.5px] text-[var(--accent)] hover:underline cursor-pointer"
                      >
                        刷新日志
                      </button>
                    </div>
                    {events.length === 0 ? (
                      <div className="text-[12px] text-[var(--faint)] py-4 text-center">暂无推送记录</div>
                    ) : (
                      <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)] max-h-[260px] overflow-y-auto">
                        {events.map((ev) => (
                          <div
                            key={ev.event_id}
                            className="px-3.5 py-2 flex items-center justify-between gap-2 text-[11.5px] tabular-nums"
                          >
                            <div className="min-w-0">
                              <span className="font-medium text-[var(--fg)]">{ev.device_name}</span>
                              {ev.member_name && (
                                <span className="text-[var(--muted)]"> · {ev.member_name}</span>
                              )}
                              <span className="text-[var(--faint)]">
                                {' '}
                                · {ev.trigger} · {ev.token_label}
                              </span>
                            </div>
                            <span className="text-[var(--faint)] shrink-0">
                              {relativeTime(ev.received_at)}
                            </span>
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
      </aside>
    </div>
  );
}
