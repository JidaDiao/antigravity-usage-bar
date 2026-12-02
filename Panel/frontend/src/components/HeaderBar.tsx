import { useState } from 'react';
import {
  ArrowLeftRight,
  Calendar,
  Hash,
  LogOut,
  Moon,
  Plug,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
} from 'lucide-react';
import type { RangeKey, Role, SourceFilter, ViewerUserIdentity } from '../types/api';
import type { ThemeMode } from '../lib/theme';
import { memberColorVar, relativeTime } from '../lib/format';
import { GaugeLogo } from './GaugeLogo';

const RANGE_OPTIONS: { key: RangeKey; label: string }[] = [
  { key: '5h', label: '近 5h' },
  { key: 'today', label: '今天' },
  { key: 'week', label: '本周' },
  { key: '7d', label: '7 天' },
  { key: '30d', label: '30 天' },
  { key: 'month', label: '本月' },
  { key: 'all', label: '全部' },
];

const SOURCE_OPTIONS: { key: SourceFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'App', label: 'App' },
  { key: 'CLI', label: 'CLI' },
];

interface HeaderBarProps {
  groupName: string;
  role: Role;
  viewerUser?: ViewerUserIdentity | null;
  range: RangeKey;
  customFrom: string;
  customTo: string;
  source: SourceFilter;
  compact: boolean;
  theme: ThemeMode;
  loading: boolean;
  lastUpdatedAt: string | null;
  nowMs: number;
  onRangeChange: (next: RangeKey) => void;
  onCustomRangeApply: (from: string, to: string) => void;
  onSourceChange: (next: SourceFilter) => void;
  onToggleCompact: () => void;
  onRefresh: () => void;
  onOpenSetup: () => void;
  onOpenAdmin?: () => void;
  onSwitchViewerUser?: () => void;
  onToggleTheme: () => void;
  onLogout: () => void;
}

export function HeaderBar({
  groupName,
  role,
  viewerUser,
  range,
  customFrom,
  customTo,
  source,
  compact,
  theme,
  loading,
  lastUpdatedAt,
  nowMs,
  onRangeChange,
  onCustomRangeApply,
  onSourceChange,
  onToggleCompact,
  onRefresh,
  onOpenSetup,
  onOpenAdmin,
  onSwitchViewerUser,
  onToggleTheme,
  onLogout,
}: HeaderBarProps) {
  const [showCustomPicker, setShowCustomPicker] = useState(false);
  const [draftFrom, setDraftFrom] = useState(customFrom);
  const [draftTo, setDraftTo] = useState(customTo);
  const [spinTick, setSpinTick] = useState(0);

  const handleRefresh = () => {
    setSpinTick((t) => t + 1);
    onRefresh();
  };

  const applyCustom = () => {
    if (!draftFrom || !draftTo || draftFrom > draftTo) return;
    onCustomRangeApply(draftFrom, draftTo);
    setShowCustomPicker(false);
  };

  return (
    <header className="sticky top-0 z-30 border-b border-[var(--line)] bg-[var(--bg)]/88 backdrop-blur-md">
      <div className="max-w-[1220px] mx-auto px-4 sm:px-6 py-3 flex flex-col gap-2.5">
        <div className="flex items-center justify-between gap-3">
          {/* Brand */}
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="h-8 w-8 rounded-lg bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center shrink-0">
              <GaugeLogo size={17} />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <h1 className="text-[15px] font-semibold tracking-tight truncate">{groupName}</h1>
                {role === 'admin' ? (
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[10.5px] font-medium bg-[var(--accent-soft)] text-[var(--accent)] shrink-0">
                    <ShieldCheck className="w-3 h-3" />
                    车主
                  </span>
                ) : viewerUser ? (
                  <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-medium bg-[var(--segment-track)] text-[var(--fg)] shrink-0">
                    <span
                      className="w-2 h-2 rounded-full shrink-0"
                      style={{ backgroundColor: memberColorVar(viewerUser.color) }}
                    />
                    {viewerUser.name}
                  </span>
                ) : null}
              </div>
              <p className="text-[11px] text-[var(--faint)] tabular-nums truncate">
                {lastUpdatedAt ? `更新于 ${relativeTime(lastUpdatedAt, nowMs)}` : '加载中…'} · Asia/Shanghai
              </p>
            </div>
          </div>

          {/* Right Action Controls */}
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={onToggleCompact}
              className="h-8 px-2.5 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--secondary)] hover:text-[var(--fg)] hover:border-[var(--faint)] flex items-center gap-1.5 transition-colors cursor-pointer tabular-nums"
              title="切换紧凑 K/M 与精确个位显示（快捷键 U）"
            >
              <Hash className="w-3.5 h-3.5 text-[var(--muted)]" />
              <span className="hidden sm:inline">{compact ? 'K/M' : '精确'}</span>
            </button>

            <button
              type="button"
              onClick={handleRefresh}
              disabled={loading}
              className="h-8 w-8 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[var(--muted)] hover:text-[var(--fg)] hover:border-[var(--faint)] flex items-center justify-center transition-colors cursor-pointer disabled:opacity-50"
              title="立即刷新"
              aria-label="立即刷新"
            >
              <RefreshCw
                key={spinTick}
                className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : spinTick > 0 ? 'animate-spin-once' : ''}`}
              />
            </button>

            <button
              type="button"
              onClick={onOpenSetup}
              className="h-8 px-2.5 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--secondary)] hover:text-[var(--fg)] hover:border-[var(--faint)] flex items-center gap-1.5 transition-colors cursor-pointer"
              title="查看客户端推送接入配置"
            >
              <Plug className="w-3.5 h-3.5 text-[var(--accent)]" />
              <span className="hidden md:inline">接入指引</span>
            </button>

            {role === 'admin' && onOpenAdmin && (
              <button
                type="button"
                onClick={onOpenAdmin}
                className="h-8 px-2.5 rounded-lg border border-[var(--accent)]/40 bg-[var(--accent-soft)] text-[var(--accent)] font-medium text-[12px] flex items-center gap-1.5 transition-colors cursor-pointer"
                title="车主管理（成员、月费分摊、配额、密钥）"
              >
                <SlidersHorizontal className="w-3.5 h-3.5" />
                <span className="hidden md:inline">管理</span>
              </button>
            )}

            {role === 'viewer' && onSwitchViewerUser && (
              <button
                type="button"
                onClick={onSwitchViewerUser}
                className="h-8 px-2.5 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--secondary)] hover:text-[var(--fg)] hover:border-[var(--faint)] flex items-center gap-1.5 transition-colors cursor-pointer"
                title="切换其他用户名或创建新用户"
              >
                <ArrowLeftRight className="w-3.5 h-3.5 text-[var(--muted)]" />
                <span className="hidden md:inline">切换用户</span>
              </button>
            )}

            <button
              type="button"
              onClick={onToggleTheme}
              className="h-8 w-8 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[var(--muted)] hover:text-[var(--fg)] flex items-center justify-center transition-colors cursor-pointer"
              title={theme === 'dark' ? '切换浅色外观' : '切换深色外观'}
              aria-label="切换主题"
            >
              {theme === 'dark' ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            </button>

            <button
              type="button"
              onClick={onLogout}
              className="h-8 w-8 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[var(--muted)] hover:text-[var(--red)] flex items-center justify-center transition-colors cursor-pointer"
              title="退出登录"
              aria-label="退出登录"
            >
              <LogOut className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {/* Filter Bar */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 relative">
            <div
              className="inline-flex items-center p-0.5 rounded-lg bg-[var(--segment-track)] border border-[var(--line)]"
              role="tablist"
              aria-label="时间范围"
            >
              {RANGE_OPTIONS.map((opt) => {
                const active = range === opt.key;
                return (
                  <button
                    key={opt.key}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => {
                      setShowCustomPicker(false);
                      onRangeChange(opt.key);
                    }}
                    className={`px-2.5 py-1 rounded-[6px] text-[12px] transition-all cursor-pointer ${
                      active
                        ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium shadow-xs'
                        : 'text-[var(--muted)] hover:text-[var(--fg)]'
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
              <button
                type="button"
                onClick={() => setShowCustomPicker((v) => !v)}
                className={`px-2.5 py-1 rounded-[6px] text-[12px] inline-flex items-center gap-1 transition-all cursor-pointer ${
                  range === 'custom'
                    ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium shadow-xs'
                    : 'text-[var(--muted)] hover:text-[var(--fg)]'
                }`}
              >
                <Calendar className="w-3 h-3" />
                {range === 'custom' ? `${customFrom.slice(5)}~${customTo.slice(5)}` : '自定义'}
              </button>
            </div>

            {showCustomPicker && (
              <div className="absolute left-0 top-10 z-40 panel-card p-3 flex flex-wrap items-center gap-2 min-w-[290px]">
                <input
                  type="date"
                  value={draftFrom}
                  onChange={(e) => setDraftFrom(e.target.value)}
                  className="panel-input h-8 px-2 text-[12px] tabular-nums"
                />
                <span className="text-[12px] text-[var(--muted)]">至</span>
                <input
                  type="date"
                  value={draftTo}
                  onChange={(e) => setDraftTo(e.target.value)}
                  className="panel-input h-8 px-2 text-[12px] tabular-nums"
                />
                <button
                  type="button"
                  onClick={applyCustom}
                  disabled={!draftFrom || !draftTo || draftFrom > draftTo}
                  className="h-8 px-3 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] font-medium disabled:opacity-40 cursor-pointer"
                >
                  应用
                </button>
              </div>
            )}
          </div>

          <div
            className="inline-flex items-center p-0.5 rounded-lg bg-[var(--segment-track)] border border-[var(--line)]"
            role="tablist"
            aria-label="来源筛选"
          >
            {SOURCE_OPTIONS.map((opt) => {
              const active = source === opt.key;
              return (
                <button
                  key={opt.key}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => onSourceChange(opt.key)}
                  className={`px-2.5 py-1 rounded-[6px] text-[12px] transition-all cursor-pointer ${
                    active
                      ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium shadow-xs'
                      : 'text-[var(--muted)] hover:text-[var(--fg)]'
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </header>
  );
}
