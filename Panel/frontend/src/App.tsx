import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle } from 'lucide-react';
import { api, ApiError } from './lib/api';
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
import { HeaderBar } from './components/HeaderBar';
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

  const [range, setRange] = useState<RangeKey>('week');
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

  const overviewReqIdRef = useRef(0);
  const myReqIdRef = useRef(0);

  const openAdminTab = (tab: AdminTab) => {
    setAdminInitialTab(tab);
    setAdminOpen(true);
  };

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
      const reqId = ++overviewReqIdRef.current;
      if (!silent) setLoading(true);
      try {
        const res = await api.getOverview({ range, source, from: customFrom, to: customTo });
        if (reqId !== overviewReqIdRef.current) return;
        setOverview(res);
        setLoadError(null);
        document.title = res.group.name;
      } catch (err) {
        if (reqId !== overviewReqIdRef.current) return;
        if (err instanceof ApiError && err.status === 401) {
          setAuth((prev) =>
            prev ? { ...prev, authenticated: false, role: null, viewer_user: null } : prev
          );
          setOverview(null);
          return;
        }
        setLoadError(err instanceof ApiError ? err.message : '拉取看板数据失败');
      } finally {
        if (!silent && reqId === overviewReqIdRef.current) setLoading(false);
      }
    },
    [isAdminAuthenticated, range, source, customFrom, customTo]
  );

  const fetchMyDashboard = useCallback(
    async (silent = false) => {
      if (!isViewerWithUser || viewerUserId === null) return;
      const reqId = ++myReqIdRef.current;
      if (!silent) setLoading(true);
      try {
        const res = await api.getMyDashboard({ range, source, from: customFrom, to: customTo });
        if (reqId !== myReqIdRef.current) return;
        setMyDashboard(res);
        setLoadError(null);
        document.title = `${res.user.name} · ${res.group_name}`;
      } catch (err) {
        if (reqId !== myReqIdRef.current) return;
        if (err instanceof ApiError && err.status === 401) {
          setAuth((prev) =>
            prev ? { ...prev, authenticated: false, role: null, viewer_user: null } : prev
          );
          setMyDashboard(null);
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
        if (!silent && reqId === myReqIdRef.current) setLoading(false);
      }
    },
    [isViewerWithUser, viewerUserId, range, source, customFrom, customTo]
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
    } else if (isViewerWithUser) {
      fetchMyDashboard(false);
    }
  }, [isAdminAuthenticated, isViewerWithUser, fetchOverview, fetchMyDashboard]);

  useEffect(() => {
    if (!isAdminAuthenticated && !isViewerWithUser) return;
    const refreshId = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        fetchActiveData(true);
      }
    }, AUTO_REFRESH_MS);
    const clockId = window.setInterval(() => setNowMs(Date.now()), 15_000);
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
      if (e.key === 'u' || e.key === 'U') {
        setCompact((c) => !c);
      } else if (e.key === 'r' || e.key === 'R') {
        fetchActiveData(false);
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
      version: prev?.version ?? '1.3.0',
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
        <div className="panel-card p-6 max-w-sm text-center space-y-3">
          <p className="text-[14px] font-medium text-[var(--red)]">{bootError}</p>
          <button
            type="button"
            onClick={checkAuth}
            className="h-9 px-4 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[13px] font-medium cursor-pointer"
          >
            重试连接
          </button>
        </div>
      </div>
    );
  }

  if (!auth) {
    return (
      <div className="min-h-screen flex items-center justify-center text-[13px] text-[var(--muted)]">
        正在加载看板…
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
    return (
      <div className="min-h-screen flex flex-col">
        <HeaderBar
          groupName={myDashboard?.group_name ?? auth.group_name}
          role="viewer"
          viewerUser={auth.viewer_user}
          range={range}
          customFrom={customFrom}
          customTo={customTo}
          source={source}
          compact={compact}
          theme={theme}
          loading={loading}
          lastUpdatedAt={myDashboard?.generated_at ?? null}
          nowMs={nowMs}
          onRangeChange={setRange}
          onCustomRangeApply={(from, to) => {
            setCustomFrom(from);
            setCustomTo(to);
            setRange('custom');
          }}
          onSourceChange={setSource}
          onToggleCompact={() => setCompact((c) => !c)}
          onRefresh={() => fetchMyDashboard(false)}
          onOpenSetup={() => setSetupOpen(true)}
          onSwitchViewerUser={handleSwitchViewerUser}
          onToggleTheme={toggleTheme}
          onLogout={handleLogout}
        />

        <main className="flex-1 max-w-[1120px] w-full mx-auto px-4 sm:px-6 py-5 space-y-4">
          {loadError && (
            <div className="rounded-xl border border-[var(--red)]/30 bg-[var(--red-soft)] px-4 py-2.5 text-[12.5px] text-[var(--red)] flex items-center justify-between gap-2">
              <span>{loadError}</span>
              <button
                type="button"
                onClick={() => fetchMyDashboard(false)}
                className="underline cursor-pointer shrink-0"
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
              onToggleCompact={() => setCompact((c) => !c)}
              onOpenSetup={() => setSetupOpen(true)}
            />
          ) : (
            <div className="panel-card p-12 text-center text-[13px] text-[var(--muted)]">
              加载中…
            </div>
          )}
        </main>

        <SetupGuideModal open={setupOpen} onClose={() => setSetupOpen(false)} />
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

  return (
    <div className="min-h-screen flex flex-col">
      <HeaderBar
        groupName={overview?.group.name ?? auth.group_name}
        role={auth.role}
        range={range}
        customFrom={customFrom}
        customTo={customTo}
        source={source}
        compact={compact}
        theme={theme}
        loading={loading}
        lastUpdatedAt={overview?.generated_at ?? null}
        nowMs={nowMs}
        onRangeChange={setRange}
        onCustomRangeApply={(from, to) => {
          setCustomFrom(from);
          setCustomTo(to);
          setRange('custom');
        }}
        onSourceChange={setSource}
        onToggleCompact={() => setCompact((c) => !c)}
        onRefresh={() => fetchOverview(false)}
        onOpenSetup={() => setSetupOpen(true)}
        onOpenAdmin={() =>
          openAdminTab(
            unassignedDevicesCount > 0 ? 'devices' : unassignedAccountsCount > 0 ? 'accounts' : 'pools'
          )
        }
        onToggleTheme={toggleTheme}
        onLogout={handleLogout}
      />

      <main className="flex-1 max-w-[1220px] w-full mx-auto px-4 sm:px-6 py-5 space-y-4">
        {loadError && (
          <div className="rounded-xl border border-[var(--red)]/30 bg-[var(--red-soft)] px-4 py-2.5 text-[12.5px] text-[var(--red)] flex items-center justify-between gap-2">
            <span>{loadError}</span>
            <button
              type="button"
              onClick={() => fetchOverview(false)}
              className="underline cursor-pointer shrink-0"
            >
              重试
            </button>
          </div>
        )}

        {/* Unassigned Devices / Accounts / Tier Mismatch Banner */}
        {overview && (unassignedDevicesCount > 0 || unassignedAccountsCount > 0 || tierMismatchCount > 0) && (
          <div className="rounded-xl border border-[var(--amber)]/35 bg-[var(--amber-soft)]/50 px-4 py-2.5 text-[12.5px] text-[var(--amber)] flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>
                待核对配置：
                {unassignedDevicesCount > 0 && <strong> {unassignedDevicesCount} 台设备待认领使用人</strong>}
                {unassignedDevicesCount > 0 && (unassignedAccountsCount > 0 || tierMismatchCount > 0) && '，'}
                {unassignedAccountsCount > 0 && <strong> {unassignedAccountsCount} 个账号待归入主账号池</strong>}
                {unassignedAccountsCount > 0 && tierMismatchCount > 0 && '，'}
                {tierMismatchCount > 0 && <strong> {tierMismatchCount} 个账号实测套餐与池档位不符</strong>}
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {unassignedDevicesCount > 0 && (
                <button
                  type="button"
                  onClick={() => openAdminTab('devices')}
                  className="px-2.5 py-1 rounded-md bg-[var(--card)] border border-[var(--amber)]/40 text-[11.5px] font-medium hover:bg-[var(--hover)] cursor-pointer"
                >
                  认领设备
                </button>
              )}
              {(unassignedAccountsCount > 0 || tierMismatchCount > 0) && (
                <button
                  type="button"
                  onClick={() => openAdminTab('accounts')}
                  className="px-2.5 py-1 rounded-md bg-[var(--card)] border border-[var(--amber)]/40 text-[11.5px] font-medium hover:bg-[var(--hover)] cursor-pointer"
                >
                  {tierMismatchCount > 0 && unassignedAccountsCount === 0 ? '核对套餐档位' : '配置账号归池'}
                </button>
              )}
            </div>
          </div>
        )}

        {overview ? (
          <>
            <OverviewHero
              data={overview}
              viewMode={viewMode}
              compact={compact}
              onToggleCompact={() => setCompact((c) => !c)}
            />

            {viewMode === 'users' ? (
              <MemberLeaderboard
                users={overview.users}
                unassignedDevices={overview.unassigned_devices}
                poolCount={overview.pools.length}
                viewMode={viewMode}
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
          <div className="panel-card p-12 text-center text-[13px] text-[var(--muted)]">
            加载中…
          </div>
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
