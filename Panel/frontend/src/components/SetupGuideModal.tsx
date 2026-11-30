import { useEffect, useState } from 'react';
import { Check, Copy, ExternalLink, Eye, EyeOff, Laptop, Sparkles, Terminal, X } from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type { SetupGuideResponse } from '../types/api';

interface SetupGuideModalProps {
  open: boolean;
  onClose: () => void;
}

function CopyButton({ text, label = '复制' }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Fallback ignored
    }
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] hover:border-[var(--accent)] text-[11.5px] text-[var(--secondary)] hover:text-[var(--fg)] inline-flex items-center gap-1 transition-colors cursor-pointer shrink-0"
    >
      {copied ? (
        <>
          <Check className="w-3 h-3 text-[var(--green)]" />
          已复制
        </>
      ) : (
        <>
          <Copy className="w-3 h-3" />
          {label}
        </>
      )}
    </button>
  );
}

export function SetupGuideModal({ open, onClose }: SetupGuideModalProps) {
  const [guide, setGuide] = useState<SetupGuideResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<'macos' | 'linux'>('macos');
  const [revealToken, setRevealToken] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getSetupGuide()
      .then((res) => {
        if (!cancelled) setGuide(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : '加载接入指引失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        className="fixed inset-0 bg-black/50 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <div className="relative z-10 w-full max-w-[600px] panel-card overflow-hidden">
        <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between gap-3">
          <div>
            <h3 className="text-[15px] font-semibold">客户端一键接入指引</h3>
            <p className="text-[12px] text-[var(--muted)]">
              仅上报聚合 Token 用量、模型占比、账号邮箱与机器基础信息，不上报对话正文与任务标题
            </p>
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

        <div className="p-5 space-y-4 max-h-[80vh] overflow-y-auto">
          {loading && !guide ? (
            <div className="py-10 text-center text-[13px] text-[var(--muted)]">加载配置中…</div>
          ) : error ? (
            <div className="p-3.5 rounded-xl bg-[var(--red-soft)] text-[var(--red)] text-[12.5px]">{error}</div>
          ) : guide ? (
            <>
              {/* One-Click Import Bundle */}
              {guide.token_visible && guide.import_uri && (
                <div className="rounded-xl border border-[var(--accent)]/35 bg-[var(--accent-soft)]/55 p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--fg)]">
                      <Sparkles className="w-3.5 h-3.5 text-[var(--accent)]" />
                      一键导入配置（macOS &amp; Linux 通用）
                    </div>
                    <div className="flex items-center gap-1.5">
                      <CopyButton text={guide.import_uri} label="复制导入链接" />
                      <a
                        href={guide.import_uri}
                        className="h-7 px-2.5 rounded-md bg-[var(--accent)] text-[var(--accent-fg)] text-[11.5px] font-medium inline-flex items-center gap-1 hover:opacity-92 transition-opacity"
                      >
                        <ExternalLink className="w-3 h-3" />
                        拉起 macOS 导入
                      </a>
                    </div>
                  </div>
                  <p className="text-[11.5px] text-[var(--secondary)]">
                    点击「拉起 macOS 导入」可直接唤起本机 Antigravity Usage Bar 确认导入；或复制链接发给车友，在 macOS 设置页点「一键导入」或在 Linux 运行下方单行命令。
                  </p>
                </div>
              )}

              {/* Endpoint & Token summary */}
              <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/60 p-4 space-y-3">
                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11.5px] text-[var(--muted)]">服务器接收地址（POST JSON，直连 HTTPS）</span>
                    <CopyButton text={guide.push_url} />
                  </div>
                  <code className="block text-[12.5px] font-mono bg-[var(--card)] border border-[var(--line)] rounded-lg px-3 py-2 break-all select-all">
                    {guide.push_url}
                  </code>
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11.5px] text-[var(--muted)]">鉴权 Bearer Token</span>
                    <div className="flex items-center gap-1.5">
                      {guide.token_visible && guide.group_token && (
                        <>
                          <button
                            type="button"
                            onClick={() => setRevealToken((v) => !v)}
                            className="h-7 px-2 rounded-md border border-[var(--line)] bg-[var(--card)] text-[11.5px] text-[var(--muted)] hover:text-[var(--fg)] inline-flex items-center gap-1 cursor-pointer"
                          >
                            {revealToken ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
                            {revealToken ? '隐藏' : '显示'}
                          </button>
                          <CopyButton text={guide.group_token} />
                        </>
                      )}
                    </div>
                  </div>
                  {guide.token_visible && guide.group_token ? (
                    <code className="block text-[12.5px] font-mono bg-[var(--card)] border border-[var(--line)] rounded-lg px-3 py-2 break-all">
                      {revealToken ? guide.group_token : '••••••••••••••••••••••••••••••••'}
                    </code>
                  ) : (
                    <div className="text-[12px] text-[var(--amber)] bg-[var(--amber-soft)] rounded-lg px-3 py-2">
                      车主已开启「隐藏通用密钥」，请向车主索取你的专属推送 Token。
                    </div>
                  )}
                </div>
              </div>

              {/* Platform tabs */}
              <div className="inline-flex p-0.5 rounded-lg bg-[var(--segment-track)] border border-[var(--line)]">
                <button
                  type="button"
                  onClick={() => setTab('macos')}
                  className={`px-3 py-1.5 rounded-[6px] text-[12px] inline-flex items-center gap-1.5 cursor-pointer ${
                    tab === 'macos'
                      ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium'
                      : 'text-[var(--muted)] hover:text-[var(--fg)]'
                  }`}
                >
                  <Laptop className="w-3.5 h-3.5" />
                  macOS 菜单栏 App
                </button>
                <button
                  type="button"
                  onClick={() => setTab('linux')}
                  className={`px-3 py-1.5 rounded-[6px] text-[12px] inline-flex items-center gap-1.5 cursor-pointer ${
                    tab === 'linux'
                      ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium'
                      : 'text-[var(--muted)] hover:text-[var(--fg)]'
                  }`}
                >
                  <Terminal className="w-3.5 h-3.5" />
                  Linux CLI / 开发机
                </button>
              </div>

              {tab === 'macos' ? (
                <ol className="space-y-2.5 text-[12.5px] text-[var(--secondary)] list-decimal pl-5">
                  <li>
                    <strong>一键导入（推荐）</strong>：直接点击上方 <strong>「拉起 macOS 导入」</strong>；或点击{' '}
                    <strong>「复制导入链接」</strong> 后，打开菜单栏 <strong>Antigravity Usage Bar → 设置 → 远程推送</strong>，点右上角{' '}
                    <strong>「一键导入」</strong> 即可自动填好地址、Token、开启定时同步并立即推送验证。
                  </li>
                  <li>
                    <strong>手动配置（兼容旧版）</strong>：打开「定时推送到服务器」开关，分别粘贴上方的服务器地址与鉴权 Token，推荐周期保持{' '}
                    <strong>{guide.recommended_interval_minutes} 分钟</strong>，点「立即推送」确认显示绿色「同步成功 · HTTP 200」。
                  </li>
                </ol>
              ) : (
                <div className="space-y-3 text-[12.5px]">
                  <p className="text-[var(--secondary)]">
                    在已安装 <code>agy-usage</code> 的 Linux 开发机终端中执行单行导入命令（自动保存配置、开启定时同步并立即验证推送）：
                  </p>
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[11.5px] text-[var(--muted)]">一键导入并首次推送（推荐）</span>
                      <CopyButton text={guide.linux_import_command} label="复制命令" />
                    </div>
                    <pre className="text-[12px] font-mono bg-[var(--bg)] border border-[var(--line)] rounded-lg p-3 overflow-x-auto whitespace-pre-wrap break-all">
                      {guide.linux_import_command}
                    </pre>
                  </div>
                  <div className="space-y-1.5 pt-1 border-t border-[var(--separator)]">
                    <div className="flex items-center justify-between">
                      <span className="text-[11.5px] text-[var(--faint)]">兼容旧版 CLI（手动参数配置）</span>
                      <CopyButton text={`${guide.linux_config_command} && ${guide.linux_push_command}`} label="复制命令" />
                    </div>
                    <pre className="text-[11.5px] font-mono bg-[var(--bg)] border border-[var(--line)] rounded-lg p-2.5 overflow-x-auto whitespace-pre-wrap break-all text-[var(--muted)]">
                      {guide.linux_config_command} &amp;&amp; {guide.linux_push_command}
                    </pre>
                  </div>
                </div>
              )}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
