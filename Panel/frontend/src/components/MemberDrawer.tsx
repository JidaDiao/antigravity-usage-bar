import { useEffect, useState } from 'react';
import { AlertTriangle, Info, Laptop, Server, X } from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type { MemberDetailResponse, RangeKey, SourceFilter } from '../types/api';
import {
  detectModelFamily,
  familyColorVar,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
  memberInitial,
  relativeTime,
} from '../lib/format';
import { TrendChart } from './TrendChart';

interface MemberDrawerProps {
  memberId: number | null;
  range: RangeKey;
  customFrom: string;
  customTo: string;
  source: SourceFilter;
  compact: boolean;
  nowMs: number;
  onClose: () => void;
}

export function MemberDrawer({
  memberId,
  range,
  customFrom,
  customTo,
  source,
  compact,
  nowMs,
  onClose,
}: MemberDrawerProps) {
  const [detail, setDetail] = useState<MemberDetailResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (memberId === null) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getMemberDetail(memberId, { range, source, from: customFrom, to: customTo })
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : '加载成员明细失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [memberId, range, source, customFrom, customTo]);

  useEffect(() => {
    if (memberId === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [memberId, onClose]);

  if (memberId === null) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="fixed inset-0 bg-black/45 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        className="relative z-10 w-full max-w-[560px] h-full bg-[var(--card)] border-l border-[var(--line)] flex flex-col overflow-hidden"
        style={{ boxShadow: 'var(--shadow-drawer)' }}
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between gap-3 shrink-0">
          {detail ? (
            <div className="flex items-center gap-3 min-w-0">
              <div
                className="h-9 w-9 rounded-full flex items-center justify-center text-[13.5px] font-semibold text-white/95 dark:text-[#16161b] shrink-0"
                style={{ backgroundColor: memberColorVar(detail.member.color) }}
              >
                {memberInitial(detail.member.name)}
              </div>
              <div className="min-w-0">
                <h3 className="text-[15px] font-semibold truncate">{detail.member.name}</h3>
                <p className="text-[12px] text-[var(--muted)] truncate">
                  {detail.member.email ?? '未绑定邮箱'} · {detail.range.from} ~ {detail.range.to}
                </p>
              </div>
            </div>
          ) : (
            <h3 className="text-[15px] font-semibold">成员用量详情</h3>
          )}
          <button
            type="button"
            onClick={onClose}
            className="h-8 w-8 rounded-lg hover:bg-[var(--hover)] text-[var(--muted)] hover:text-[var(--fg)] flex items-center justify-center cursor-pointer"
            aria-label="关闭"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {loading && !detail ? (
            <div className="py-12 text-center text-[13px] text-[var(--muted)]">加载成员明细中…</div>
          ) : error ? (
            <div className="p-4 rounded-xl bg-[var(--red-soft)] text-[var(--red)] text-[13px]">{error}</div>
          ) : detail ? (
            <>
              {/* Hero Totals */}
              <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/60 p-4 space-y-3">
                <div className="flex items-baseline justify-between gap-2">
                  <span
                    className="text-[28px] font-semibold tracking-tight tabular-nums"
                    title={formatExact(detail.overall.total_tokens)}
                  >
                    {formatTokens(detail.overall.total_tokens, compact)}
                  </span>
                  <span className="text-[12px] text-[var(--muted)] tabular-nums">
                    缓存命中 {formatPercent(detail.overall.cache_share)}
                  </span>
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
                  <span>输入 {formatTokens(detail.overall.input_tokens, compact)}</span>
                  <span>输出 {formatTokens(detail.overall.output_tokens, compact)}</span>
                  <span>缓存 {formatTokens(detail.overall.cache_read_tokens, compact)}</span>
                  <span>·</span>
                  <span>{formatExact(detail.overall.responses)} 调用</span>
                  <span>{formatExact(detail.overall.tool_calls)} 工具</span>
                  <span>{formatExact(detail.overall.user_prompts)} 提问</span>
                </div>

                {(detail.member.daily_quota || detail.member.monthly_quota) && (
                  <div className="pt-2 border-t border-[var(--separator)] grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {detail.member.daily_quota && (
                      <div className="text-[11.5px] space-y-1">
                        <div className="flex justify-between tabular-nums">
                          <span className="text-[var(--muted)]">今日警戒</span>
                          <span
                            className={
                              detail.member.daily_quota.level === 'exceeded'
                                ? 'text-[var(--red)] font-medium'
                                : detail.member.daily_quota.level === 'warning'
                                ? 'text-[var(--amber)] font-medium'
                                : 'text-[var(--secondary)]'
                            }
                          >
                            {formatTokens(detail.member.daily_quota.used, compact)} /{' '}
                            {formatTokens(detail.member.daily_quota.limit, compact)}
                          </span>
                        </div>
                        <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${Math.min(detail.member.daily_quota.ratio * 100, 100)}%`,
                              backgroundColor:
                                detail.member.daily_quota.level === 'exceeded'
                                  ? 'var(--red)'
                                  : detail.member.daily_quota.level === 'warning'
                                  ? 'var(--amber)'
                                  : 'var(--accent)',
                            }}
                          />
                        </div>
                      </div>
                    )}
                    {detail.member.monthly_quota && (
                      <div className="text-[11.5px] space-y-1">
                        <div className="flex justify-between tabular-nums">
                          <span className="text-[var(--muted)]">本月警戒</span>
                          <span
                            className={
                              detail.member.monthly_quota.level === 'exceeded'
                                ? 'text-[var(--red)] font-medium'
                                : detail.member.monthly_quota.level === 'warning'
                                ? 'text-[var(--amber)] font-medium'
                                : 'text-[var(--secondary)]'
                            }
                          >
                            {formatTokens(detail.member.monthly_quota.used, compact)} /{' '}
                            {formatTokens(detail.member.monthly_quota.limit, compact)}
                          </span>
                        </div>
                        <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${Math.min(detail.member.monthly_quota.ratio * 100, 100)}%`,
                              backgroundColor:
                                detail.member.monthly_quota.level === 'exceeded'
                                  ? 'var(--red)'
                                  : detail.member.monthly_quota.level === 'warning'
                                  ? 'var(--amber)'
                                  : 'var(--accent)',
                            }}
                          />
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Member Trend */}
              <div className="space-y-2">
                <TrendChart
                  series={detail.series}
                  compact={compact}
                  allowMemberStack={false}
                  height={136}
                />
              </div>

              {/* Member Devices */}
              <div className="space-y-2.5">
                <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">
                  名下设备（{detail.devices.length} 台）
                </h4>
                <div className="space-y-2">
                  {detail.devices.map((dev) => (
                    <div
                      key={dev.device_id}
                      className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/45 p-3.5 space-y-2"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <div className="h-8 w-8 rounded-lg bg-[var(--segment-track)] text-[var(--secondary)] flex items-center justify-center shrink-0">
                            {dev.platform === 'macos' ? (
                              <Laptop className="w-4 h-4" />
                            ) : (
                              <Server className="w-4 h-4" />
                            )}
                          </div>
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="text-[13px] font-medium text-[var(--fg)] truncate">
                                {dev.display_name}
                              </span>
                              <span
                                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10.5px] ${
                                  dev.is_online
                                    ? 'bg-[var(--green-soft)] text-[var(--green)]'
                                    : 'bg-[var(--segment-track)] text-[var(--faint)]'
                                }`}
                              >
                                {dev.is_online ? '在线' : '离线'}
                              </span>
                            </div>
                            <p className="text-[11px] text-[var(--faint)] truncate">
                              {dev.hostname} · {dev.os_version} ({dev.arch}) · v{dev.client_version}
                            </p>
                          </div>
                        </div>
                        <div className="text-right tabular-nums shrink-0">
                          <div className="text-[13.5px] font-semibold">
                            {formatTokens(dev.usage.total_tokens, compact)}
                          </div>
                          <div className="text-[11px] text-[var(--faint)]">
                            {relativeTime(dev.last_received_at, nowMs)}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--muted)] tabular-nums pt-1 border-t border-[var(--separator)]">
                        <span>
                          入 {formatTokens(dev.usage.input_tokens, compact)} · 出{' '}
                          {formatTokens(dev.usage.output_tokens, compact)} · 缓存{' '}
                          {formatPercent(dev.usage.cache_share)}
                        </span>
                        <span>
                          {formatExact(dev.usage.responses)} 调用 · {dev.file_count} 日志
                        </span>
                      </div>

                      {dev.read_failures > 0 && (
                        <div className="flex items-center gap-1.5 text-[11px] text-[var(--amber)]">
                          <AlertTriangle className="w-3.5 h-3.5" />
                          上次本地扫描有 {dev.read_failures} 个文件读取失败
                        </div>
                      )}
                      {dev.has_pre_window_history && dev.local_all_tokens !== null && (
                        <div className="flex items-center gap-1.5 text-[11px] text-[var(--faint)]">
                          <Info className="w-3.5 h-3.5" />
                          该设备本地累计历史为 {formatTokens(dev.local_all_tokens, compact)}（含接入前 90 天以上旧日志）
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              {/* Member Models */}
              {detail.models.length > 0 && (
                <div className="space-y-2.5">
                  <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">模型偏好</h4>
                  <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)]">
                    {detail.models.map((m) => (
                      <div
                        key={`${m.model ?? '__null__'}-${m.display_name}`}
                        className="px-3.5 py-2.5 flex items-center justify-between gap-2 text-[12.5px]"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className="w-2 h-2 rounded-full shrink-0"
                            style={{
                              backgroundColor: familyColorVar(detectModelFamily(m.model, m.display_name)),
                            }}
                          />
                          <span className="truncate">{m.display_name}</span>
                        </div>
                        <div className="flex items-center gap-2 tabular-nums shrink-0">
                          <span className="font-medium">{formatTokens(m.total_tokens, compact)}</span>
                          <span className="text-[11px] text-[var(--muted)] w-11 text-right">
                            {formatPercent(m.share)}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
