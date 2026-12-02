import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  AlertCircle,
  ArrowLeftRight,
  Calendar,
  Hash,
  Keyboard,
  LogOut,
  Moon,
  MoreHorizontal,
  Plug,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
} from 'lucide-react';
import type { RangeKey, Role, SourceFilter, ViewerUserIdentity } from '../types/api';
import type { ThemeMode } from '../lib/theme';
import { memberColorVar, relativeTime } from '../lib/format';
import { useDismiss } from '../lib/motion';
import { GaugeLogo } from './GaugeLogo';
import { SegmentedControl } from './ui/SegmentedControl';

export const RANGE_OPTIONS: { key: RangeKey; label: string }[] = [
  { key: '5h', label: '近 5h' },
  { key: 'today', label: '今天' },
  { key: 'week', label: '本周' },
  { key: '7d', label: '7 天' },
  { key: '30d', label: '30 天' },
  { key: 'month', label: '本月' },
  { key: 'all', label: '全部' },
];

const SOURCE_OPTIONS: { key: SourceFilter; label: string }[] = [
  { key: 'all', label: '全部来源' },
  { key: 'App', label: 'App' },
  { key: 'CLI', label: 'CLI' },
];

export interface PendingItem {
  key: string;
  label: string;
  actionLabel: string;
  onAction: () => void;
}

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
  pendingItems?: PendingItem[];
  onRangeChange: (next: RangeKey) => void;
  onCustomRangeApply: (from: string, to: string) => void;
  onSourceChange: (next: SourceFilter) => void;
  onToggleCompact: () => void;
  onRefresh: () => void;
  onOpenSetup: () => void;
  onOpenAdmin?: () => void;
  onSwitchViewerUser?: () => void;
  onOpenShortcuts?: () => void;
  onToggleTheme: () => void;
  onLogout: () => void;
}

interface MenuAction {
  key: string;
  label: string;
  icon: ReactNode;
  onSelect: () => void;
  danger?: boolean;
  hint?: string;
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
  pendingItems = [],
  onRangeChange,
  onCustomRangeApply,
  onSourceChange,
  onToggleCompact,
  onRefresh,
  onOpenSetup,
  onOpenAdmin,
  onSwitchViewerUser,
  onOpenShortcuts,
  onToggleTheme,
  onLogout,
}: HeaderBarProps) {
  const [showCustomPicker, setShowCustomPicker] = useState(false);
  const [draftFrom, setDraftFrom] = useState(customFrom);
  const [draftTo, setDraftTo] = useState(customTo);
  const [spinTick, setSpinTick] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);
  const [pendingOpen, setPendingOpen] = useState(false);
  const [scrolled, setScrolled] = useState(false);

  const pickerRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const pendingRef = useRef<HTMLDivElement>(null);
  useDismiss(pickerRef, showCustomPicker, useCallback(() => setShowCustomPicker(false), []));
  useDismiss(menuRef, menuOpen, useCallback(() => setMenuOpen(false), []));
  useDismiss(pendingRef, pendingOpen, useCallback(() => setPendingOpen(false), []));

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 4);
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  useEffect(() => {
    setDraftFrom(customFrom);
    setDraftTo(customTo);
  }, [customFrom, customTo]);

  const handleRefresh = () => {
    setSpinTick((t) => t + 1);
    onRefresh();
  };

  const applyCustom = () => {
    if (!draftFrom || !draftTo || draftFrom > draftTo) return;
    onCustomRangeApply(draftFrom, draftTo);
    setShowCustomPicker(false);
  };

  const fresh = lastUpdatedAt ? nowMs - Date.parse(lastUpdatedAt) < 90_000 : false;

  const menuActions: MenuAction[] = [
    {
      key: 'compact',
      label: compact ? '显示精确数值' : '显示 K / M 简写',
      icon: <Hash className="w-4 h-4" />,
      onSelect: onToggleCompact,
      hint: 'U',
    },
    { key: 'setup', label: '接入指引', icon: <Plug className="w-4 h-4" />, onSelect: onOpenSetup },
    ...(role === 'admin' && onOpenAdmin
      ? [{ key: 'admin', label: '车主管理', icon: <SlidersHorizontal className="w-4 h-4" />, onSelect: onOpenAdmin }]
      : []),
    ...(role === 'viewer' && onSwitchViewerUser
      ? [{ key: 'switch', label: '切换用户', icon: <ArrowLeftRight className="w-4 h-4" />, onSelect: onSwitchViewerUser }]
      : []),
    {
      key: 'theme',
      label: theme === 'dark' ? '浅色外观' : '深色外观',
      icon: theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />,
      onSelect: onToggleTheme,
    },
    ...(onOpenShortcuts
      ? [{ key: 'keys', label: '键盘快捷键', icon: <Keyboard className="w-4 h-4" />, onSelect: onOpenShortcuts, hint: '?' }]
      : []),
    { key: 'logout', label: '退出登录', icon: <LogOut className="w-4 h-4" />, onSelect: onLogout, danger: true },
  ];

  return (
    <header
      className={`sticky top-0 z-30 transition-[background-color,box-shadow,border-color] duration-300 border-b ${
        scrolled
          ? 'bg-[var(--bg)]/85 backdrop-blur-xl border-[var(--line)] shadow-[0_8px_24px_-18px_rgba(40,30,10,0.35)]'
          : 'bg-[var(--bg)] border-transparent'
      }`}
    >
      <div className="max-w-[1220px] mx-auto px-4 sm:px-6 pt-3 pb-2.5 flex flex-col gap-3">
        <div className="flex items-center justify-between gap-3">
          {/* Brand */}
          <div className="flex items-center gap-3 min-w-0">
            <div className="h-9 w-9 rounded-[12px] bg-[var(--fg)] text-[var(--bg)] flex items-center justify-center shrink-0">
              <GaugeLogo size={18} />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2 min-w-0">
                <h1 className="text-[16px] font-semibold tracking-[-0.01em] truncate">{groupName}</h1>
                {role === 'admin' ? (
                  <span className="hidden sm:inline-flex items-center gap-1 px-1.5 py-[1px] rounded-md text-[11px] font-semibold bg-[var(--accent-soft)] text-[var(--accent)] shrink-0">
                    <ShieldCheck className="w-3 h-3" />
                    车主
                  </span>
                ) : viewerUser ? (
                  <span className="inline-flex items-center gap-1.5 px-2 py-[1px] rounded-full text-[12px] font-medium bg-[var(--segment-track)] text-[var(--fg)] shrink-0">
                    <span className="w-2 h-2 rounded-full" style={{ backgroundColor: memberColorVar(viewerUser.color) }} />
                    {viewerUser.name}
                  </span>
                ) : null}
              </div>
              <p className="flex items-center gap-1.5 text-[12px] text-[var(--faint)] tabular-nums truncate">
                <span
                  className={`inline-block w-1.5 h-1.5 rounded-full shrink-0 ${
                    fresh ? 'bg-[var(--green)] online-dot' : 'bg-[var(--faint)]/60'
                  }`}
                  aria-hidden="true"
                />
                {loading && !lastUpdatedAt
                  ? '加载中…'
                  : lastUpdatedAt
                  ? `${relativeTime(lastUpdatedAt, nowMs)}更新 · 每 30 秒自动刷新`
                  : '加载中…'}
              </p>
            </div>
          </div>

          {/* Actions */}
          <div className="flex items-center gap-1.5 shrink-0">
            {pendingItems.length > 0 && (
              <div className="relative" ref={pendingRef}>
                <button
                  type="button"
                  onClick={() => setPendingOpen((v) => !v)}
                  aria-expanded={pendingOpen}
                  className="press h-9 px-3 rounded-[12px] bg-[var(--amber-soft)] text-[var(--amber)] text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <AlertCircle className="w-4 h-4" />
                  <span className="hidden sm:inline">{pendingItems.length} 项待处理</span>
                  <span className="sm:hidden tabular-nums">{pendingItems.length}</span>
                </button>
                {pendingOpen && (
                  <div
                    className="anim-pop absolute right-0 mt-2 w-[300px] max-w-[calc(100vw-2rem)] panel-card p-2 z-40"
                    style={{ boxShadow: 'var(--shadow-pop)' }}
                  >
                    <p className="px-2.5 pt-1.5 pb-2 text-[12px] text-[var(--muted)]">处理后数据会归到正确的人和订阅池</p>
                    {pendingItems.map((item) => (
                      <div
                        key={item.key}
                        className="flex items-center justify-between gap-3 px-2.5 py-2 rounded-[10px] hover:bg-[var(--hover)]"
                      >
                        <span className="text-[13px] text-[var(--fg)]">{item.label}</span>
                        <button
                          type="button"
                          onClick={() => {
                            setPendingOpen(false);
                            item.onAction();
                          }}
                          className="press shrink-0 h-7 px-2.5 rounded-[8px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium cursor-pointer"
                        >
                          {item.actionLabel}
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            <button
              type="button"
              onClick={onToggleCompact}
              className="press icon-btn !w-auto px-3 gap-1.5 text-[12.5px] hidden md:inline-flex tabular-nums"
              title="切换 K/M 简写与精确数值（快捷键 U）"
            >
              <Hash className="w-3.5 h-3.5" />
              {compact ? 'K/M' : '精确'}
            </button>

            <button
              type="button"
              onClick={handleRefresh}
              disabled={loading}
              className="press icon-btn disabled:opacity-60"
              title="立即刷新（快捷键 R）"
              aria-label="立即刷新"
            >
              <RefreshCw
                key={spinTick}
                className={`w-4 h-4 ${loading ? 'animate-spin' : spinTick > 0 ? 'animate-spin-once' : ''}`}
              />
            </button>

            <button
              type="button"
              onClick={onOpenSetup}
              className="press icon-btn !w-auto px-3 gap-1.5 text-[12.5px] hidden md:inline-flex"
              title="查看客户端推送接入配置"
            >
              <Plug className="w-3.5 h-3.5" />
              接入指引
            </button>

            {role === 'admin' && onOpenAdmin && (
              <button
                type="button"
                onClick={onOpenAdmin}
                className="press h-9 px-3 rounded-[12px] bg-[var(--fg)] text-[var(--bg)] text-[12.5px] font-semibold hidden md:inline-flex items-center gap-1.5 cursor-pointer hover:opacity-90"
                title="车主管理（成员、订阅池、设备、密钥）"
              >
                <SlidersHorizontal className="w-3.5 h-3.5" />
                管理
              </button>
            )}

            {role === 'viewer' && onSwitchViewerUser && (
              <button
                type="button"
                onClick={onSwitchViewerUser}
                className="press icon-btn !w-auto px-3 gap-1.5 text-[12.5px] hidden md:inline-flex"
                title="切换其他用户名或创建新用户"
              >
                <ArrowLeftRight className="w-3.5 h-3.5" />
                切换用户
              </button>
            )}

            <button
              type="button"
              onClick={onToggleTheme}
              className="press icon-btn hidden md:inline-flex"
              title={theme === 'dark' ? '切换浅色外观' : '切换深色外观'}
              aria-label="切换主题"
            >
              {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>

            <div className="relative" ref={menuRef}>
              <button
                type="button"
                onClick={() => setMenuOpen((v) => !v)}
                aria-expanded={menuOpen}
                aria-haspopup="menu"
                className="press icon-btn"
                title="更多"
                aria-label="更多操作"
              >
                <MoreHorizontal className="w-4 h-4" />
              </button>
              {menuOpen && (
                <div
                  role="menu"
                  className="anim-pop absolute right-0 mt-2 w-[220px] panel-card p-1.5 z-40"
                  style={{ boxShadow: 'var(--shadow-pop)' }}
                >
                  {menuActions.map((action) => (
                    <button
                      key={action.key}
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMenuOpen(false);
                        action.onSelect();
                      }}
                      className={`w-full flex items-center gap-2.5 px-2.5 h-9 rounded-[9px] text-[13px] text-left cursor-pointer hover:bg-[var(--hover)] ${
                        action.danger ? 'text-[var(--red)]' : 'text-[var(--fg)]'
                      }`}
                    >
                      <span className={action.danger ? '' : 'text-[var(--muted)]'}>{action.icon}</span>
                      <span className="flex-1">{action.label}</span>
                      {action.hint && (
                        <kbd className="text-[11px] text-[var(--faint)] font-sans border border-[var(--line)] rounded px-1">
                          {action.hint}
                        </kbd>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Filter rail: scrolls horizontally on phones instead of wrapping labels */}
        <div className="flex items-center gap-2 -mx-4 pl-4 pr-8 sm:mx-0 sm:px-0 scroll-rail">
          <SegmentedControl
            ariaLabel="时间范围"
            options={RANGE_OPTIONS}
            value={range === 'custom' ? null : range}
            onChange={(key) => {
              setShowCustomPicker(false);
              onRangeChange(key);
            }}
          />
          <div className="relative shrink-0">
            <button
              type="button"
              onPointerDown={(e) => e.stopPropagation()}
              onClick={() => setShowCustomPicker((v) => !v)}
              aria-expanded={showCustomPicker}
              className={`press h-[38px] px-3 rounded-[12px] text-[13px] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer tabular-nums ${
                range === 'custom'
                  ? 'bg-[var(--fg)] text-[var(--bg)] font-semibold'
                  : 'bg-[var(--segment-track)] text-[var(--muted)] hover:text-[var(--fg)]'
              }`}
            >
              <Calendar className="w-3.5 h-3.5" />
              {range === 'custom' ? `${customFrom.slice(5)} ~ ${customTo.slice(5)}` : '自定义'}
            </button>
          </div>
          <span className="w-px h-5 bg-[var(--line)] shrink-0 mx-0.5" aria-hidden="true" />
          <SegmentedControl ariaLabel="来源筛选" options={SOURCE_OPTIONS} value={source} onChange={onSourceChange} />
        </div>

        {showCustomPicker && (
          <div
            ref={pickerRef}
            className="anim-pop panel-card p-3 flex flex-wrap items-center gap-2 self-start"
            style={{ boxShadow: 'var(--shadow-pop)', transformOrigin: 'top left' }}
          >
            <input
              type="date"
              value={draftFrom}
              onChange={(e) => setDraftFrom(e.target.value)}
              className="panel-input h-9 px-2.5 text-[13px] tabular-nums"
              aria-label="开始日期"
            />
            <span className="text-[13px] text-[var(--muted)]">至</span>
            <input
              type="date"
              value={draftTo}
              onChange={(e) => setDraftTo(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && applyCustom()}
              className="panel-input h-9 px-2.5 text-[13px] tabular-nums"
              aria-label="结束日期"
            />
            <button
              type="button"
              onClick={applyCustom}
              disabled={!draftFrom || !draftTo || draftFrom > draftTo}
              className="press h-9 px-4 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[13px] font-semibold disabled:opacity-40 cursor-pointer"
            >
              应用
            </button>
            {draftFrom > draftTo && <span className="text-[12px] text-[var(--red)]">开始日期不能晚于结束日期</span>}
          </div>
        )}
      </div>
    </header>
  );
}
