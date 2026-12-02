import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { ArrowRight, LogOut, Moon, Plus, Search, Sun, UserCheck } from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type { ViewerUserIdentity } from '../types/api';
import type { ThemeMode } from '../lib/theme';
import { memberColorVar, memberInitial } from '../lib/format';
import { GaugeLogo } from './GaugeLogo';

interface ViewerIdentityGateProps {
  groupName: string;
  version: string;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onSelected: (user: ViewerUserIdentity) => void;
  onLogout: () => void;
}

export function ViewerIdentityGate({
  groupName,
  theme,
  onToggleTheme,
  onSelected,
  onLogout,
}: ViewerIdentityGateProps) {
  const [users, setUsers] = useState<ViewerUserIdentity[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [username, setUsername] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const onLogoutRef = useRef(onLogout);
  onLogoutRef.current = onLogout;

  useEffect(() => {
    let cancelled = false;
    setLoadingList(true);
    api
      .getViewerUsers()
      .then((res) => {
        if (!cancelled) setUsers(res.users);
      })
      .catch((err) => {
        if (!cancelled) {
          if (err instanceof ApiError && err.status === 401) {
            onLogoutRef.current();
            return;
          }
          setError(err instanceof ApiError ? err.message : '加载已有用户名列表失败');
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingList(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const trimmed = username.trim();

  const exactMatch = useMemo(() => {
    if (!trimmed) return null;
    const lowered = trimmed.toLowerCase();
    return users.find((u) => u.name.trim().toLowerCase() === lowered) ?? null;
  }, [users, trimmed]);

  const filteredUsers = useMemo(() => {
    if (!trimmed) return users;
    const lowered = trimmed.toLowerCase();
    return users.filter((u) => u.name.toLowerCase().includes(lowered));
  }, [users, trimmed]);

  const handleSelectExisting = async (user: ViewerUserIdentity) => {
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.selectViewerUser({ user_id: user.id });
      onSelected(res.viewer_user);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onLogout();
        return;
      }
      setError(err instanceof ApiError ? err.message : '进入失败，请稍后重试');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!trimmed || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = exactMatch
        ? await api.selectViewerUser({ user_id: exactMatch.id })
        : await api.selectViewerUser({ username: trimmed, create_if_missing: true });
      onSelected(res.viewer_user);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onLogout();
        return;
      }
      setError(err instanceof ApiError ? err.message : '操作失败，请稍后重试');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col items-center justify-center px-4 py-10 relative">
      <div className="fixed top-5 right-5 flex items-center gap-2">
        <button
          type="button"
          onClick={onToggleTheme}
          className="h-9 w-9 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[var(--muted)] hover:text-[var(--fg)] flex items-center justify-center transition-colors cursor-pointer"
          title={theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
          aria-label="切换深浅色"
        >
          {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </button>
        <button
          type="button"
          onClick={onLogout}
          className="h-9 px-3 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--muted)] hover:text-[var(--red)] inline-flex items-center gap-1.5 transition-colors cursor-pointer"
          title="退出登录"
        >
          <LogOut className="w-3.5 h-3.5" />
          退出
        </button>
      </div>

      <div className="w-full max-w-[440px] panel-card p-6 sm:p-7 space-y-5">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 rounded-xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center shrink-0">
            <GaugeLogo size={21} />
          </div>
          <div className="min-w-0">
            <h1 className="text-[16px] font-semibold tracking-tight truncate">{groupName}</h1>
            <p className="text-[12px] text-[var(--muted)]">
              选择已有用户名进入，或直接输入新用户名创建
            </p>
          </div>
        </div>

        {/* Create or enter by username */}
        <form onSubmit={handleSubmit} className="space-y-3">
          <div className="space-y-1.5">
            <label
              htmlFor="viewer-username-input"
              className="text-[12px] font-medium text-[var(--secondary)] flex items-center gap-1.5"
            >
              <Search className="w-3.5 h-3.5 text-[var(--muted)]" />
              你的用户名
            </label>
            <input
              id="viewer-username-input"
              type="text"
              autoFocus
              maxLength={80}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="输入已有用户名，或直接填一个新用户名"
              className="panel-input w-full h-10 px-3 text-[13.5px]"
            />
          </div>

          {error && (
            <div className="text-[12px] text-[var(--red)] bg-[var(--red-soft)] border border-[var(--red)]/25 rounded-lg px-3 py-2">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={!trimmed || submitting}
            className="w-full h-10 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[13.5px] font-medium hover:opacity-92 disabled:opacity-45 transition-opacity cursor-pointer disabled:cursor-not-allowed inline-flex items-center justify-center gap-1.5"
          >
            {submitting ? (
              '正在进入…'
            ) : exactMatch ? (
              <>
                <UserCheck className="w-4 h-4" />
                以「{exactMatch.name}」进入我的界面
              </>
            ) : trimmed ? (
              <>
                <Plus className="w-4 h-4" />
                创建用户「{trimmed}」并进入
              </>
            ) : (
              <>
                <ArrowRight className="w-4 h-4" />
                输入用户名进入或创建
              </>
            )}
          </button>
        </form>

        {/* Existing users directory */}
        <div className="pt-3 border-t border-[var(--separator)] space-y-2.5">
          <div className="flex items-center justify-between text-[12px]">
            <span className="font-medium text-[var(--secondary)]">
              已有用户名{users.length > 0 ? `（${users.length}）` : ''}
            </span>
            <span className="text-[11px] text-[var(--faint)]">点击直接进入</span>
          </div>

          {loadingList ? (
            <div className="py-5 text-center text-[12px] text-[var(--faint)]">正在加载用户名列表…</div>
          ) : filteredUsers.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--line)] bg-[var(--bg)]/50 px-4 py-4 text-center text-[12px] text-[var(--muted)]">
              {users.length === 0
                ? '目前还没有创建任何用户，在上方输入你的用户名即可立即创建。'
                : `没有匹配「${trimmed}」的已有用户，可直接点击上方按钮创建新用户。`}
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2 max-h-[220px] overflow-y-auto pr-0.5">
              {filteredUsers.map((user) => (
                <button
                  key={user.id}
                  type="button"
                  disabled={submitting}
                  onClick={() => handleSelectExisting(user)}
                  className="flex items-center gap-2.5 px-3 py-2 rounded-xl border border-[var(--separator)] bg-[var(--bg)]/60 hover:border-[var(--accent)]/50 hover:bg-[var(--hover)] text-left transition-colors cursor-pointer disabled:opacity-50 min-w-0 group"
                >
                  <span
                    className="h-7 w-7 rounded-full flex items-center justify-center text-[12px] font-semibold text-white/95 dark:text-[#16161b] shrink-0"
                    style={{ backgroundColor: memberColorVar(user.color) }}
                  >
                    {memberInitial(user.name)}
                  </span>
                  <span className="text-[13px] font-medium text-[var(--fg)] group-hover:text-[var(--accent)] truncate flex-1">
                    {user.name}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
