import { useCallback, useEffect, useState } from 'react';
import { api, ApiError } from './lib/api';
import { useTheme } from './lib/theme';
import type { AuthMeResponse, OverviewResponse, RangeKey, Role, SourceFilter } from './types/api';
import { LoginGate } from './components/LoginGate';
import { HeaderBar } from './components/HeaderBar';
import { OverviewHero } from './components/OverviewHero';
import { MemberLeaderboard } from './components/MemberLeaderboard';
import { BreakdownSection } from './components/BreakdownSection';
import { MemberDrawer } from './components/MemberDrawer';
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

  const [range, setRange] = useState<RangeKey>('today');
  const [customFrom, setCustomFrom] = useState<string>(weekAgoDateShanghai);
  const [customTo, setCustomTo] = useState<string>(todayDateShanghai);
  const [source, setSource] = useState<SourceFilter>('all');
  const [compact, setCompact] = useState<boolean>(true);

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const [selectedMemberId, setSelectedMemberId] = useState<number | null>(null);
  const [setupOpen, setSetupOpen] = useState<boolean>(false);
  const [adminOpen, setAdminOpen] = useState<boolean>(false);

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

  const fetchOverview = useCallback(
    async (silent = false) => {
      if (!auth?.authenticated) return;
      if (!silent) setLoading(true);
      try {
        const res = await api.getOverview({ range, source, from: customFrom, to: customTo });
        setOverview(res);
        setLoadError(null);
        document.title = res.group.name;
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setAuth((prev) => (prev ? { ...prev, authenticated: false, role: null } : prev));
          setOverview(null);
          return;
        }
        setLoadError(err instanceof ApiError ? err.message : '拉取看板数据失败');
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [auth?.authenticated, range, source, customFrom, customTo]
  );

  useEffect(() => {
    if (auth?.authenticated) {
      fetchOverview(false);
    }
  }, [auth?.authenticated, fetchOverview]);

  // Auto-refresh every 30s & tick relative timestamps every 15s.
  useEffect(() => {
    if (!auth?.authenticated) return;
    const refreshId = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        fetchOverview(true);
      }
    }, AUTO_REFRESH_MS);
    const clockId = window.setInterval(() => setNowMs(Date.now()), 15_000);
    return () => {
      window.clearInterval(refreshId);
      window.clearInterval(clockId);
    };
  }, [auth?.authenticated, fetchOverview]);

  // Keyboard shortcut: 'U' toggles K/M compact vs exact (matching Usage Bar).
  useEffect(() => {
    if (!auth?.authenticated) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === 'u' || e.key === 'U') {
        setCompact((c) => !c);
      } else if (e.key === 'r' || e.key === 'R') {
        fetchOverview(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [auth?.authenticated, fetchOverview]);

  const handleLoginSuccess = (role: Role, groupName: string) => {
    setAuth((prev) => ({
      authenticated: true,
      role,
      group_name: groupName,
      version: prev?.version ?? '1.0.0',
    }));
  };

  const handleLogout = async () => {
    try {
      await api.logout();
    } finally {
      setSelectedMemberId(null);
      setSetupOpen(false);
      setAdminOpen(false);
      setOverview(null);
      setAuth((prev) => (prev ? { ...prev, authenticated: false, role: null } : prev));
    }
  };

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

  const showCost =
    overview !== null &&
    overview.group.monthly_plan_cost !== null &&
    overview.group.monthly_plan_cost > 0;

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
        onOpenAdmin={() => setAdminOpen(true)}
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

        {overview ? (
          <>
            <OverviewHero
              data={overview}
              compact={compact}
              onToggleCompact={() => setCompact((c) => !c)}
            />

            <MemberLeaderboard
              members={overview.members}
              compact={compact}
              showCost={showCost}
              costCurrency={overview.group.cost_currency}
              nowMs={nowMs}
              onSelectMember={setSelectedMemberId}
              onOpenSetup={() => setSetupOpen(true)}
            />

            <BreakdownSection
              models={overview.models}
              sources={overview.sources}
              devices={overview.devices}
              compact={compact}
              nowMs={nowMs}
              onSelectMember={setSelectedMemberId}
            />
          </>
        ) : (
          <div className="panel-card p-12 text-center text-[13px] text-[var(--muted)]">
            正在拉取全组用量数据…
          </div>
        )}
      </main>

      <footer className="max-w-[1220px] w-full mx-auto px-4 sm:px-6 py-5 text-[11.5px] text-[var(--faint)] flex flex-wrap items-center justify-between gap-2">
        <span>Antigravity Usage Panel v{auth.version} · 仅统计聚合 Token，不含对话正文</span>
        <span>快捷键：U 切换 K/M 与精确值 · R 刷新</span>
      </footer>

      <MemberDrawer
        memberId={selectedMemberId}
        range={range}
        customFrom={customFrom}
        customTo={customTo}
        source={source}
        compact={compact}
        nowMs={nowMs}
        onClose={() => setSelectedMemberId(null)}
      />

      <SetupGuideModal open={setupOpen} onClose={() => setSetupOpen(false)} />

      <AdminDrawer
        open={adminOpen}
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
