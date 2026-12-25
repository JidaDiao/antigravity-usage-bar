import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError, setUnauthorizedHandler } from './lib/api';
import { useTheme } from './lib/theme';
import type {
  AdminTab,
  AuthMeResponse,
  OverviewResponse,
  RangeKey,
  Role,
  SourceFilter,
  ViewerPersonalDashboardResponse,
  ViewerUserIdentity,
  ViewMode,
} from './types/api';
import { LoginGate } from './components/LoginGate';
import { ViewerIdentityGate } from './components/ViewerIdentityGate';
import { ViewerDashboard } from './components/ViewerDashboard';
import { HeaderBar, type PendingItem } from './components/HeaderBar';
import { HistoryFilterBar, RANGE_OPTIONS } from './components/HistoryFilterBar';
import { QuotaChargeStrip, type ChargeSource } from './components/QuotaCharge';
import { ShortcutsDialog } from './components/ShortcutsDialog';
import { DashboardSkeleton } from './components/ui/Skeleton';
import { OverviewHero } from './components/OverviewHero';
import { MemberLeaderboard } from './components/MemberLeaderboard';
import { PoolLeaderboard } from './components/PoolLeaderboard';
import { BreakdownSection } from './components/BreakdownSection';
import { MemberDrawer } from './components/MemberDrawer';
import { PoolDrawer } from './components/PoolDrawer';
import { SetupGuideModal } from './components/SetupGuideModal';
import { AdminDrawer } from './components/AdminDrawer';

const AUTO_REFRESH_MS = 30_000;

function todayDateShanghai(): string {
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
  return formatter.format(new Date());
}

function weekAgoDateShanghai(): string {
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
  return formatter.format(new Date(Date.now() - 6 * 86_400_000));
}

export default function App() {
  const { theme, toggleTheme } = useTheme();

  const [auth, setAuth] = useState<AuthMeResponse | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);

  const [range, setRange] = useState<RangeKey>('cycle');
  const [customFrom, setCustomFrom] = useState<string>(weekAgoDateShanghai);
  const [customTo, setCustomTo] = useState<string>(todayDateShanghai);
  const [source, setSource] = useState<SourceFilter>('all');
  const [viewMode, setViewMode] = useState<ViewMode>('users');
  const [compact, setCompact] = useState<boolean>(true);

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [myDashboard, setMyDashboard] = useState<ViewerPersonalDashboardResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const [selectedUserId, setSelectedUserId] = useState<number | null>(null);
  const [selectedPoolId, setSelectedPoolId] = useState<number | null>(null);
  const [setupOpen, setSetupOpen] = useState<boolean>(false);
  const [adminOpen, setAdminOpen] = useState<boolean>(false);
  const [adminInitialTab, setAdminInitialTab] = useState<AdminTab>('devices');
  const [shortcutsOpen, setShortcutsOpen] = useState<boolean>(false);

  const overviewReqIdRef = useRef(0);
  const myReqIdRef = useRef(0);
  const inFlightRef = useRef(false);
  const overviewAbortRef = useRef<AbortController | null>(null);
  const myAbortRef = useRef<AbortController | null>(null);

  const openAdminTab = (tab: AdminTab) => {
    setAdminInitialTab(tab);
    setAdminOpen(true);
  };

  const handleSessionExpired = useCallback(() => {
    overviewAbortRef.current?.abort();
    myAbortRef.current?.abort();
    overviewAbortRef.current = null;
    myAbortRef.current = null;
    inFlightRef.current = false;
    overviewReqIdRef.current += 1;
    myReqIdRef.current += 1;
    setLoading(false);
    setSelectedUserId(null);
    setSelectedPoolId(null);
    setSetupOpen(false);
    setAdminOpen(false);
    setOverview(null);
    setMyDashboard(null);
    setLoadError(null);
    setAuth((prev) =>
      prev ? { ...prev, authenticated: false, role: null, viewer_user: null } : prev
    );
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(handleSessionExpired);
    return () => setUnauthorizedHandler(null);
  }, [handleSessionExpired]);

  const checkAuth = useCallback(async () => {
    try {
      const me = await api.getMe();
      setAuth(me);
      setBootError(null);
      document.title = me.group_name;
    } catch (err) {
      setBootError(err instanceof ApiError ? err.message : '无法连接到服务端');
    }
  }, []);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  const isAdminAuthenticated = Boolean(auth?.authenticated && auth.role === 'admin');
  const isViewerWithUser = Boolean(auth?.authenticated && auth.role === 'viewer' && auth.viewer_user);
  const viewerUserId = auth?.viewer_user?.id ?? null;

  const fetchOverview = useCallback(
    async (silent = false) => {
      if (!isAdminAuthenticated) return;
      if (silent && inFlightRef.current) return;
      if (!silent) {
        overviewAbortRef.current?.abort();
      }
      const controller = new AbortController();
      overviewAbortRef.current = controller;
      inFlightRef.current = true;
      const reqId = ++overviewReqIdRef.current;
      if (!silent) setLoading(true);
      try {
        const res = await api.getOverview(
          { range, source, from: customFrom, to: customTo },
          { signal: controller.signal }
        );
        if (reqId !== overviewReqIdRef.current || controller.signal.aborted) return;
        setOverview(res);
        setLoadError(null);
        document.title = res.group.name;
      } catch (err) {
        if (controller.signal.aborted || (err as Error)?.name === 'AbortError') return;
        if (reqId !== overviewReqIdRef.current) return;
        if (err instanceof ApiError && err.status === 401) {
          handleSessionExpired();
          return;
        }
        setLoadError(err instanceof ApiError ? err.message : '拉取看板数据失败');
      } finally {
        if (overviewAbortRef.current === controller) {
          overviewAbortRef.current = null;
          inFlightRef.current = false;
        }
        if (!silent && reqId === overviewReqIdRef.current) setLoading(false);
      }
    },
    [isAdminAuthenticated, range, source, customFrom, customTo, handleSessionExpired]
  );

  const fetchMyDashboard = useCallback(
    async (silent = false) => {
      if (!isViewerWithUser || viewerUserId === null) return;
      if (silent && inFlightRef.current) return;
      if (!silent) {
        myAbortRef.current?.abort();
      }
      const controller = new AbortController();
      myAbortRef.current = controller;
      inFlightRef.current = true;
      const reqId = ++myReqIdRef.current;
      if (!silent) setLoading(true);
      try {
        const res = await api.getMyDashboard(
          { range, source, from: customFrom, to: customTo },
          { signal: controller.signal }
        );
        if (reqId !== myReqIdRef.current || controller.signal.aborted) return;
        setMyDashboard(res);
        setLoadError(null);
        document.title = `${res.user.name} · ${res.group_name}`;
      } catch (err) {
        if (controller.signal.aborted || (err as Error)?.name === 'AbortError') return;
        if (reqId !== myReqIdRef.current) return;
        if (err instanceof ApiError && err.status === 401) {
          handleSessionExpired();
          return;
        }
        if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
          setAuth((prev) => (prev ? { ...prev, viewer_user: null } : prev));
          setMyDashboard(null);
          setLoadError(null);
          return;
        }
        setLoadError(err instanceof ApiError ? err.message : '拉取个人订阅数据失败');
      } finally {
        if (myAbortRef.current === controller) {
          myAbortRef.current = null;
          inFlightRef.current = false;
        }
        if (!silent && reqId === myReqIdRef.current) setLoading(false);
      }
    },
    [isViewerWithUser, viewerUserId, range, source, customFrom, customTo, handleSessionExpired]
  );

  const fetchActiveData = useCallback(
    (silent = false) => {
      if (isAdminAuthenticated) {
        return fetchOverview(silent);
      }
      if (isViewerWithUser) {
        return fetchMyDashboard(silent);
      }
      return Promise.resolve();
    },
    [isAdminAuthenticated, isViewerWithUser, fetchOverview, fetchMyDashboard]
  );

  useEffect(() => {
    if (isAdminAuthenticated) {
      fetchOverview(false);
      return () => {
        overviewAbortRef.current?.abort();
      };
    } else if (isViewerWithUser) {
      fetchMyDashboard(false);
      return () => {
        myAbortRef.current?.abort();
      };
    }
    return undefined;
  }, [isAdminAuthenticated, isViewerWithUser, fetchOverview, fetchMyDashboard]);

  useEffect(() => {
    if (!isAdminAuthenticated && !isViewerWithUser) return;
    const refreshId = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        fetchActiveData(true);
      }
    }, AUTO_REFRESH_MS);
    const clockId = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        setNowMs(Date.now());
      }
    }, 15_000);
    return () => {
      window.clearInterval(refreshId);
      window.clearInterval(clockId);
    };
  }, [isAdminAuthenticated, isViewerWithUser, fetchActiveData]);

  useEffect(() => {
    if (!isAdminAuthenticated && !isViewerWithUser) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      // Leave shortcuts alone while a drawer or dialog owns the keyboard.
      if (document.querySelector('[role="dialog"]')) return;
      const key = e.key.toLowerCase();
      if (key === 'u') {
        setCompact((c) => !c);
      } else if (key === 'r') {
        fetchActiveData(false);
      } else if (key === 'v' && isAdminAuthenticated) {
        setViewMode((m) => (m === 'users' ? 'pools' : 'users'));
      } else if (e.key === '?') {
        setShortcutsOpen(true);
      } else if (/^[1-9]$/.test(e.key)) {
        const opt = RANGE_OPTIONS[Number(e.key) - 1];
        if (opt) setRange(opt.key);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isAdminAuthenticated, isViewerWithUser, fetchActiveData]);

  const handleLoginSuccess = (role: Role, groupName: string, viewerUser: ViewerUserIdentity | null) => {
    overviewReqIdRef.current += 1;
    myReqIdRef.current += 1;
    setLoading(false);
    setLoadError(null);
    setOverview(null);
    setMyDashboard(null);
    setAuth((prev) => ({
      authenticated: true,
      role,
      viewer_user: viewerUser,
      group_name: groupName,
      version: prev?.version ?? '1.7.0',
    }));
  };

  const handleViewerSelected = (user: ViewerUserIdentity) => {
    myReqIdRef.current += 1;
    setLoading(false);
    setLoadError(null);
    setMyDashboard(null);
    setAuth((prev) => (prev ? { ...prev, viewer_user: user } : prev));
  };

  const handleSwitchViewerUser = async () => {
    myReqIdRef.current += 1;
    try {
      await api.clearViewerUser();
    } finally {
      myReqIdRef.current += 1;
      setLoading(false);
      setSetupOpen(false);
      setMyDashboard(null);
      setLoadError(null);
      setAuth((prev) => (prev ? { ...prev, viewer_user: null } : prev));
    }
  };

  const handleLogout = useCallback(async () => {
    overviewReqIdRef.current += 1;
    myReqIdRef.current += 1;
    try {
      await api.logout();
    } finally {
      overviewReqIdRef.current += 1;
      myReqIdRef.current += 1;
      setLoading(false);
      setSelectedUserId(null);
      setSelectedPoolId(null);
      setSetupOpen(false);
      setAdminOpen(false);
      setOverview(null);
      setMyDashboard(null);
      setLoadError(null);
      setAuth((prev) =>
        prev ? { ...prev, authenticated: false, role: null, viewer_user: null } : prev
      );
    }
  }, []);

  if (bootError) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6">
        <div className="panel-card p-6 max-w-sm text-center space-y-3 anim-rise">
          <p className="text-[15px] font-semibold text-[var(--fg)]">暂时连不上看板服务</p>
          <p className="text-[13px] text-[var(--muted)]">{bootError}</p>
          <button
            type="button"
            onClick={checkAuth}
            className="press h-10 px-4 rounded-[12px] bg-[var(--fg)] text-[var(--bg)] text-[13px] font-semibold cursor-pointer"
          >
            重试连接
          </button>
        </div>
      </div>
    );
  }

  if (!auth) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-3 text-[13px] text-[var(--muted)]">
        <span className="h-2 w-24 rounded-full skeleton" />
        正在连接看板…
      </div>
    );
  }

  if (!auth.authenticated || !auth.role) {
    return (
      <LoginGate
        groupName={auth.group_name}
        version={auth.version}
        theme={theme}
        onToggleTheme={toggleTheme}
        onSuccess={handleLoginSuccess}
      />
    );
  }

  // Regular viewer logged in with password -> select existing username or create new username.
  if (auth.role === 'viewer' && !auth.viewer_user) {
    return (
      <ViewerIdentityGate
        groupName={auth.group_name}
        version={auth.version}
        theme={theme}
        onToggleTheme={toggleTheme}
        onSelected={handleViewerSelected}
        onLogout={handleLogout}
      />
    );
  }

  // Regular viewer personal view: ONLY sees own participated subscriptions, own usage, co-sharers & shares %.
  if (auth.role === 'viewer' && auth.viewer_user) {
    const viewerFilterBar = (
      <HistoryFilterBar
        range={range}
        customFrom={customFrom}
        customTo={customTo}
        source={source}
        showTopDivider={(myDashboard?.subscriptions.length ?? 0) > 0}
        onRangeChange={setRange}
        onCustomRangeApply={(from, to) => {
          setCustomFrom(from);
          setCustomTo(to);
          setRange('custom');
        }}
        onSourceChange={setSource}
      />
    );

    return (
      <div className="min-h-screen flex flex-col">
        <HeaderBar
          groupName={myDashboard?.group_name ?? auth.group_name}
          role="viewer"
          viewerUser={auth.viewer_user}
          compact={compact}
          theme={theme}
          loading={loading}
          lastUpdatedAt={myDashboard?.generated_at ?? null}
          nowMs={nowMs}
          onToggleCompact={() => setCompact((c) => !c)}
          onRefresh={() => fetchMyDashboard(false)}
          onOpenSetup={() => setSetupOpen(true)}
          onSwitchViewerUser={handleSwitchViewerUser}
          onOpenShortcuts={() => setShortcutsOpen(true)}
          onToggleTheme={toggleTheme}
          onLogout={handleLogout}
        />

        <main className="flex-1 max-w-[1120px] w-full mx-auto px-4 sm:px-6 pt-3 pb-12 space-y-4">
          {loadError && (
            <div className="anim-rise rounded-[14px] bg-[var(--red-soft)] px-4 py-3 text-[13px] text-[var(--red)] flex items-center justify-between gap-2" role="alert">
              <span>{loadError}</span>
              <button
                type="button"
                onClick={() => fetchMyDashboard(false)}
                className="press h-7 px-3 rounded-[8px] bg-[var(--card)] font-medium cursor-pointer shrink-0"
              >
                重试
              </button>
            </div>
          )}

          {myDashboard ? (
            <ViewerDashboard
              data={myDashboard}
              compact={compact}
              nowMs={nowMs}
              filterBar={viewerFilterBar}
              onToggleCompact={() => setCompact((c) => !c)}
              onOpenSetup={() => setSetupOpen(true)}
            />
          ) : (
            <DashboardSkeleton />
          )}
        </main>

        <SetupGuideModal open={setupOpen} onClose={() => setSetupOpen(false)} />
        <ShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      </div>
    );
  }

  const showCost =
    overview !== null &&
    ((overview.group.monthly_plan_cost !== null && overview.group.monthly_plan_cost > 0) ||
      overview.group.cost_source === 'mixed_currency');

  const unassignedDevicesCount = overview?.fleet.unassigned_device_count ?? 0;
  const unassignedAccountsCount = overview?.fleet.unassigned_account_count ?? 0;
  const tierMismatchCount = overview?.fleet.tier_mismatch_count ?? 0;

  const pendingItems: PendingItem[] = [];
  if (unassignedDevicesCount > 0) {
    pendingItems.push({
      key: 'devices',
      label: `${unassignedDevicesCount} 台设备待认领使用人`,
      actionLabel: '认领',
      onAction: () => openAdminTab('devices'),
    });
  }
  if (unassignedAccountsCount > 0) {
    pendingItems.push({
      key: 'accounts',
      label: `${unassignedAccountsCount} 个账号待归入订阅池`,
      actionLabel: '归池',
      onAction: () => openAdminTab('accounts'),
    });
  }
  if (tierMismatchCount > 0) {
    pendingItems.push({
      key: 'tiers',
      label: `${tierMismatchCount} 个账号套餐与池档位不符`,
      actionLabel: '核对',
      onAction: () => openAdminTab('accounts'),
    });
  }

  const chargeSources: ChargeSource[] = (overview?.pools ?? []).map((p) => ({
    id: p.id,
    name: p.name,
    color: p.color,
    planType: p.plan_type,
    participantCount: p.participant_count,
    weeklyQuota: p.weekly_quota,
    liveQuota: p.live_quota,
    quotaWeekly: p.quota_weekly,
    tokensWeek: p.tokens_week,
  }));

  return (
    <div className="min-h-screen flex flex-col">
      <HeaderBar
        groupName={overview?.group.name ?? auth.group_name}
        role={auth.role}
        compact={compact}
        theme={theme}
        loading={loading}
        lastUpdatedAt={overview?.generated_at ?? null}
        nowMs={nowMs}
        onToggleCompact={() => setCompact((c) => !c)}
        onRefresh={() => fetchOverview(false)}
        onOpenSetup={() => setSetupOpen(true)}
        pendingItems={pendingItems}
        onOpenAdmin={() =>
          openAdminTab(
            unassignedDevicesCount > 0 ? 'devices' : unassignedAccountsCount > 0 ? 'accounts' : 'pools'
          )
        }
        onOpenShortcuts={() => setShortcutsOpen(true)}
        onToggleTheme={toggleTheme}
        onLogout={handleLogout}
      />

      <main className="flex-1 max-w-[1220px] w-full mx-auto px-4 sm:px-6 pt-3 pb-12 space-y-4">
        {loadError && (
          <div className="anim-rise rounded-[14px] bg-[var(--red-soft)] px-4 py-3 text-[13px] text-[var(--red)] flex items-center justify-between gap-2" role="alert">
            <span>{loadError}</span>
            <button
              type="button"
              onClick={() => fetchOverview(false)}
              className="press h-7 px-3 rounded-[8px] bg-[var(--card)] font-medium cursor-pointer shrink-0"
            >
              重试
            </button>
          </div>
        )}

        {overview ? (
          <>
            <QuotaChargeStrip
              sources={chargeSources}
              nowMs={nowMs}
              compact={compact}
              onOpenPool={setSelectedPoolId}
              onSelectUser={setSelectedUserId}
            />

            <HistoryFilterBar
              range={range}
              customFrom={customFrom}
              customTo={customTo}
              source={source}
              showTopDivider={chargeSources.length > 0}
              onRangeChange={setRange}
              onCustomRangeApply={(from, to) => {
                setCustomFrom(from);
                setCustomTo(to);
                setRange('custom');
              }}
              onSourceChange={setSource}
            />

            <OverviewHero
              data={overview}
              viewMode={viewMode}
              compact={compact}
              nowMs={nowMs}
              onToggleCompact={() => setCompact((c) => !c)}
            />

            {viewMode === 'users' ? (
              <MemberLeaderboard
                users={overview.users}
                unassignedDevices={overview.unassigned_devices}
                poolCount={overview.pools.length}
                viewMode={viewMode}
                range={range}
                compact={compact}
                showCost={showCost}
                costCurrency={overview.group.cost_currency}
                nowMs={nowMs}
                onViewModeChange={setViewMode}
                onSelectUser={setSelectedUserId}
                onSelectPool={setSelectedPoolId}
                onOpenSetup={() => setSetupOpen(true)}
                onOpenAdminDevices={() => openAdminTab('devices')}
              />
            ) : (
              <PoolLeaderboard
                pools={overview.pools}
                unassignedPool={overview.unassigned_pool}
                userCount={overview.users.length}
                viewMode={viewMode}
                range={range}
                compact={compact}
                nowMs={nowMs}
                onViewModeChange={setViewMode}
                onSelectPool={setSelectedPoolId}
                onSelectUser={setSelectedUserId}
                onOpenAdminTab={openAdminTab}
              />
            )}

            <BreakdownSection
              models={overview.models}
              sources={overview.sources}
              devices={overview.devices}
              compact={compact}
              nowMs={nowMs}
              onSelectUser={setSelectedUserId}
              onOpenAdminDevices={() => openAdminTab('devices')}
            />
          </>
        ) : (
          <DashboardSkeleton />
        )}
      </main>

      <MemberDrawer
        memberId={selectedUserId}
        range={range}
        customFrom={customFrom}
        customTo={customTo}
        source={source}
        compact={compact}
        nowMs={nowMs}
        onClose={() => setSelectedUserId(null)}
        onSelectPool={(pid) => {
          setSelectedUserId(null);
          setSelectedPoolId(pid);
        }}
      />

      <PoolDrawer
        poolId={selectedPoolId}
        range={range}
        customFrom={customFrom}
        customTo={customTo}
        source={source}
        compact={compact}
        nowMs={nowMs}
        onClose={() => setSelectedPoolId(null)}
        onSelectUser={(uid) => {
          setSelectedPoolId(null);
          setSelectedUserId(uid);
        }}
      />

      <SetupGuideModal open={setupOpen} onClose={() => setSetupOpen(false)} />
      <ShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />

      <AdminDrawer
        open={adminOpen}
        initialTab={adminInitialTab}
        role={auth.role}
        onClose={() => setAdminOpen(false)}
        onElevated={() => {
          setAuth((prev) => (prev ? { ...prev, role: 'admin' } : prev));
          fetchOverview(true);
        }}
        onDataChanged={() => {
          fetchOverview(true);
          checkAuth();
        }}
      />
    </div>
  );
}
