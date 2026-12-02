import { useState, type FormEvent } from 'react';
import { ArrowRight, Eye, EyeOff, Lock, Moon, Sun } from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type { Role, ViewerUserIdentity } from '../types/api';
import type { ThemeMode } from '../lib/theme';
import { GaugeLogo } from './GaugeLogo';

interface LoginGateProps {
  groupName: string;
  version: string;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onSuccess: (role: Role, groupName: string, viewerUser: ViewerUserIdentity | null) => void;
}

/** Decorative shared battery: three members' colours charge in once when the page opens. */
export function BrandBattery({ className = '' }: { className?: string }) {
  const segments = [
    { color: 'var(--mc-indigo)', width: 30 },
    { color: 'var(--mc-emerald)', width: 22 },
    { color: 'var(--mc-coral)', width: 14 },
  ];
  return (
    <div className={`flex items-center gap-[4px] ${className}`} aria-hidden="true">
      <div className="relative flex-1 h-14 rounded-[16px] border-[2.5px] border-[var(--tank-shell)] bg-[var(--tank-empty)] p-[4px]">
        <div className="relative h-full w-full rounded-[10px] overflow-hidden flex gap-[3px]">
          {segments.map((seg, i) => (
            <div
              key={i}
              className="tank-seg h-full rounded-[7px]"
              style={{ width: `${seg.width}%`, backgroundColor: seg.color, ['--i' as string]: i }}
            />
          ))}
          {[25, 50, 75].map((p) => (
            <span key={p} className="absolute top-2 bottom-2 w-px bg-[var(--line)]" style={{ left: `${p}%` }} />
          ))}
        </div>
      </div>
      <span className="w-[7px] h-6 rounded-r-[4px] bg-[var(--tank-shell)]" />
    </div>
  );
}

export function LoginGate({ groupName, version, theme, onToggleTheme, onSuccess }: LoginGateProps) {
  const [password, setPassword] = useState('');
  const [reveal, setReveal] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shakeKey, setShakeKey] = useState(0);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!password.trim() || loading) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.login(password.trim(), false);
      onSuccess(res.role, res.group_name, res.viewer_user ?? null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '登录失败，请检查网络后重试');
      setShakeKey((k) => k + 1);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col items-center justify-center px-5 py-12 relative">
      <button
        type="button"
        onClick={onToggleTheme}
        className="press icon-btn fixed top-5 right-5"
        title={theme === 'dark' ? '切换浅色外观' : '切换深色外观'}
        aria-label="切换深浅色"
      >
        {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
      </button>

      <div className="w-full max-w-[400px] anim-rise">
        <div className="flex items-center gap-3 mb-8">
          <div className="h-11 w-11 rounded-[14px] bg-[var(--fg)] text-[var(--bg)] flex items-center justify-center shrink-0">
            <GaugeLogo size={22} />
          </div>
          <div className="min-w-0">
            <h1 className="text-[20px] font-semibold tracking-[-0.015em] truncate">{groupName}</h1>
            <p className="text-[13px] text-[var(--muted)]">大家共用的订阅，还剩多少一眼就知道</p>
          </div>
        </div>

        <BrandBattery className="mb-8" />

        <form
          key={shakeKey}
          onSubmit={handleSubmit}
          className={`panel-card p-5 sm:p-6 space-y-4 ${shakeKey > 0 ? 'anim-shake' : ''}`}
        >
          <div className="space-y-2">
            <label
              htmlFor="panel-password"
              className="text-[13px] font-semibold text-[var(--secondary)] flex items-center gap-1.5"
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
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (error) setError(null);
                }}
                placeholder="查看密码或车主密码"
                aria-invalid={Boolean(error)}
                className={`panel-input w-full h-11 pl-3.5 pr-11 text-[14px] ${error ? '!border-[var(--red)]' : ''}`}
              />
              <button
                type="button"
                onClick={() => setReveal((v) => !v)}
                className="absolute right-2 top-1/2 -translate-y-1/2 h-8 w-8 rounded-[8px] flex items-center justify-center text-[var(--muted)] hover:text-[var(--fg)] hover:bg-[var(--hover)] cursor-pointer"
                tabIndex={-1}
                aria-label={reveal ? '隐藏密码' : '显示密码'}
              >
                {reveal ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
            {error ? (
              <p className="text-[12.5px] text-[var(--red)]" role="alert">
                {error}
              </p>
            ) : (
              <p className="text-[12.5px] text-[var(--faint)]">密码由车主设置；车主密码可进入管理</p>
            )}
          </div>

          <button
            type="submit"
            disabled={loading || !password.trim()}
            className="press group w-full h-11 rounded-[12px] bg-[var(--fg)] text-[var(--bg)] text-[14px] font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:cursor-not-allowed disabled:bg-[var(--segment-track)] disabled:text-[var(--muted)]"
          >
            {loading ? '验证中…' : '进入看板'}
            {!loading && (
              <ArrowRight className="w-4 h-4 transition-transform duration-200 group-enabled:group-hover:translate-x-0.5" />
            )}
          </button>
        </form>

        <p className="mt-6 text-center text-[12px] text-[var(--faint)] tabular-nums">Antigravity 拼车看板 · v{version}</p>
      </div>
    </div>
  );
}
