import { useEffect, useRef, useState } from 'react';
import { Check, Copy, ExternalLink, Eye, EyeOff, Laptop, Sparkles, Terminal, X } from 'lucide-react';
import { api, ApiError } from '../lib/api';
import { copyToClipboard } from '../lib/clipboard';
import type { SetupGuideResponse } from '../types/api';
import { OverlayShell } from './ui/OverlayShell';

interface SetupGuideModalProps {
  open: boolean;
  onClose: () => void;
}

function CopyButton({
  text,
  label = '复制',
  title,
}: {
  text: string;
  label?: string;
  title?: string;
}) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  const handleCopy = async () => {
    if (await copyToClipboard(text)) {
      setCopied(true);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => {
        timerRef.current = null;
        setCopied(false);
      }, 1800);
    }
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      title={title}
      className="h-7 px-2.5 rounded-md border border-[var(--line)] bg-[var(--card)] hover:border-[var(--accent)] text-[12px] text-[var(--secondary)] hover:text-[var(--fg)] inline-flex items-center gap-1 transition-colors cursor-pointer shrink-0"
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



  return (
    <OverlayShell open={open} onClose={onClose} variant="modal" widthClass="max-w-[600px]" ariaLabel="客户端接入指引">
      <div className="panel-card overflow-hidden max-h-[88dvh] flex flex-col" style={{ boxShadow: 'var(--shadow-pop)' }}>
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

        <div className="p-5 space-y-4 flex-1 min-h-0 overflow-y-auto">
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
                      一键导入配置（终端 &amp; macOS 通用）
                    </div>
                    <div className="flex items-center gap-1.5">
                      <CopyButton
                        text={guide.linux_import_command}
                        label="复制导入命令"
                        title="复制完整终端命令，可直接粘贴到 Linux / SSH 终端回车执行，也可粘贴到 macOS 一键导入"
                      />
                      <a
                        href={guide.import_uri}
                        className="press h-7 px-2.5 rounded-[8px] bg-[var(--fg)] text-[var(--bg)] text-[12px] font-medium inline-flex items-center gap-1 hover:opacity-92 transition-opacity"
                      >
                        <ExternalLink className="w-3 h-3" />
                        拉起 macOS 导入
                      </a>
                    </div>
                  </div>
                  <pre className="text-[12px] font-mono bg-[var(--card)]/90 border border-[var(--line)] rounded-lg px-3 py-2 overflow-x-auto whitespace-pre-wrap break-all select-all text-[var(--fg)]">
                    {guide.linux_import_command}
                  </pre>
                  <p className="text-[12px] text-[var(--secondary)]">
                    <strong>Linux / SSH 终端</strong>：复制上方命令直接粘贴回车，即可保存配置并首次推送；
                    <strong>macOS</strong>：点「拉起 macOS 导入」，或复制命令后在设置页点「一键导入」（自动识别内嵌{' '}
                    <code>agy-sync://</code> 链接）。
                  </p>
                </div>
              )}

              {/* Endpoint & Token summary */}
              <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/60 p-4 space-y-3">
                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px] text-[var(--muted)]">服务器接收地址（POST JSON，直连 HTTPS）</span>
                    <CopyButton text={guide.push_url} />
                  </div>
                  <code className="block text-[12.5px] font-mono bg-[var(--card)] border border-[var(--line)] rounded-lg px-3 py-2 break-all select-all">
                    {guide.push_url}
                  </code>
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px] text-[var(--muted)]">鉴权 Bearer Token</span>
                    <div className="flex items-center gap-1.5">
                      {guide.token_visible && guide.group_token && (
                        <>
                          <button
                            type="button"
                            onClick={() => setRevealToken((v) => !v)}
                            className="h-7 px-2 rounded-md border border-[var(--line)] bg-[var(--card)] text-[12px] text-[var(--muted)] hover:text-[var(--fg)] inline-flex items-center gap-1 cursor-pointer"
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
                <div className="space-y-3">
                  <ol className="space-y-2.5 text-[12.5px] text-[var(--secondary)] list-decimal pl-5">
                    <li>
                      <strong>一键导入（推荐）</strong>：直接点击上方 <strong>「拉起 macOS 导入」</strong>；或点击{' '}
                      <strong>「复制导入命令」</strong> 后，打开菜单栏 <strong>Antigravity Usage Bar → 设置 → 远程推送</strong>，点右上角{' '}
                      <strong>「一键导入」</strong>（会自动识别命令中的 <code>agy-sync://</code> 链接），即可填好地址、Token、开启定时同步并立即推送验证。
                    </li>
                    <li>
                      <strong>手动配置（兼容旧版）</strong>：打开「定时推送到服务器」开关，分别粘贴上方的服务器地址与鉴权 Token，推荐周期保持{' '}
                      <strong>{guide.recommended_interval_minutes} 分钟</strong>，点「立即推送」确认显示绿色「同步成功 · HTTP 200」。
                    </li>
                    <li>
                      <strong>可选：开启本机超额拦截（普通会话）</strong>：在设置页的「本机超额拦截」卡片点击「开启本机拦截」，即可在超额时自动暂停桌面 App / CLI 普通会话调用（不影响已有其他 Hook）。
                    </li>
                  </ol>
                  {guide.token_visible && guide.import_uri && (
                    <div className="pt-2 border-t border-[var(--separator)] flex items-center justify-between gap-2 text-[12px] text-[var(--faint)]">
                      <span>仅需分享裸协议链接（非终端命令）</span>
                      <CopyButton
                        text={guide.import_uri}
                        label="复制 agy-sync:// 链接"
                        title="仅用于 macOS 浏览器唤起或设置页粘贴，不能直接在终端执行"
                      />
                    </div>
                  )}
                </div>
              ) : (
                <div className="space-y-3 text-[12.5px]">
                  <p className="text-[var(--secondary)]">
                    在已安装 <code>agy-usage</code> 的 Linux / SSH 服务器终端中直接粘贴执行（自动保存配置、开启定时同步并立即验证推送）：
                  </p>
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-[var(--muted)]">一键导入并首次推送（推荐）</span>
                      <CopyButton text={guide.linux_import_command} label="复制命令" />
                    </div>
                    <pre className="text-[12px] font-mono bg-[var(--bg)] border border-[var(--line)] rounded-lg p-3 overflow-x-auto whitespace-pre-wrap break-all select-all">
                      {guide.linux_import_command}
                    </pre>
                  </div>
                  <p className="text-[12px] text-[var(--muted)]">
                    提示：若远端提示不支持 <code>import</code>，先执行 <code>agy-usage update</code>；SSH 断开后若需持续定时推送，请确保已启用{' '}
                    <code>systemctl --user enable --now agy-usage.service</code> 与 <code>loginctl enable-linger &quot;$USER&quot;</code>。
                  </p>
                  <div className="space-y-1.5 pt-1 border-t border-[var(--separator)]">
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-[var(--faint)]">兼容旧版 CLI（手动参数配置）</span>
                      <CopyButton text={`${guide.linux_config_command} && ${guide.linux_push_command}`} label="复制命令" />
                    </div>
                    <pre className="text-[12px] font-mono bg-[var(--bg)] border border-[var(--line)] rounded-lg p-2.5 overflow-x-auto whitespace-pre-wrap break-all select-all text-[var(--muted)]">
                      {guide.linux_config_command} &amp;&amp; {guide.linux_push_command}
                    </pre>
                  </div>
                  <div className="space-y-1.5 pt-1 border-t border-[var(--separator)]">
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-[var(--muted)]">可选：安装全局 Hook 本机预算拦截（仅普通会话）</span>
                      <CopyButton text="agy-usage guard install && agy-usage guard status" label="复制命令" />
                    </div>
                    <pre className="text-[12px] font-mono bg-[var(--bg)] border border-[var(--line)] rounded-lg p-2.5 overflow-x-auto whitespace-pre-wrap break-all select-all text-[var(--secondary)]">
                      agy-usage guard install &amp;&amp; agy-usage guard status
                    </pre>
                  </div>
                </div>
              )}
            </>
          ) : null}
        </div>
      </div>
    </OverlayShell>
  );
}
