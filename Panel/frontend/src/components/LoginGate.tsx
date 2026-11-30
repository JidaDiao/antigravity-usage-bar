import { useState, type FormEvent } from 'react';
import { Eye, EyeOff, Lock, Moon, Sun } from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type { Role } from '../types/api';
import type { ThemeMode } from '../lib/theme';
import { GaugeLogo } from './GaugeLogo';

interface LoginGateProps {
  groupName: string;
  version: string;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onSuccess: (role: Role, groupName: string) => void;
}

export function LoginGate({
  groupName,
  version,
  theme,
  onToggleTheme,
  onSuccess,
}: LoginGateProps) {
  const [password, setPassword] = useState('');
  const [reveal, setReveal] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!password.trim() || loading) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.login(password.trim(), false);
      onSuccess(res.role, res.group_name);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '登录失败，请检查网络后重试');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col items-center justify-center px-4 py-10 relative">
      <button
        type="button"
        onClick={onToggleTheme}
        className="fixed top-5 right-5 h-9 w-9 rounded-lg border border-[var(--line)] bg-[var(--card)] text-[var(--muted)] hover:text-[var(--fg)] flex items-center justify-center transition-colors cursor-pointer"
        title={theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
        aria-label="切换深浅色"
      >
        {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
      </button>

      <div className="w-full max-w-[380px] panel-card p-6 sm:p-7">
        <div className="flex items-center gap-3 mb-5">
          <div className="h-10 w-10 rounded-xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center shrink-0">
            <GaugeLogo size={21} />
          </div>
          <div className="min-w-0">
            <h1 className="text-[16px] font-semibold tracking-tight truncate">{groupName}</h1>
            <p className="text-[12px] text-[var(--muted)]">
              Antigravity 家庭组 / 拼车用量面板
            </p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor="panel-password"
              className="text-[12px] font-medium text-[var(--secondary)] flex items-center gap-1.5"
            >
              <Lock className="w-3.5 h-3.5 text-[var(--muted)]" />
              访问密码
            </label>
            <div className="relative">
              <input
                id="panel-password"
                type={reveal ? 'text' : 'password'}
                autoFocus
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="输入拼车查看密码或车主管理员密码"
                className="panel-input w-full h-10 pl-3 pr-10 text-[13.5px]"
              />
              <button
                type="button"
                onClick={() => setReveal((v) => !v)}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--muted)] hover:text-[var(--fg)] p-1 cursor-pointer"
                tabIndex={-1}
                aria-label={reveal ? '隐藏密码' : '显示密码'}
              >
                {reveal ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
            <p className="text-[11.5px] text-[var(--faint)]">
              输入管理员密码可直接解锁车主管理权限，登录状态默认保持 30 天。
            </p>
          </div>

          {error && (
            <div className="text-[12px] text-[var(--red)] bg-[var(--red-soft)] border border-[var(--red)]/25 rounded-lg px-3 py-2">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading || !password.trim()}
            className="w-full h-10 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[13.5px] font-medium hover:opacity-92 disabled:opacity-45 transition-opacity cursor-pointer disabled:cursor-not-allowed"
          >
            {loading ? '验证中…' : '进入看板'}
          </button>
        </form>
      </div>

      <p className="mt-5 text-[11.5px] text-[var(--faint)] tabular-nums">
        Antigravity Usage Panel v{version} · Asia/Shanghai
      </p>
    </div>
  );
}
