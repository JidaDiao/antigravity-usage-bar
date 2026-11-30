import { useMemo, useState } from 'react';
import type { MemberOverviewItem, SeriesBucket, UsageSeries } from '../types/api';
import {
  formatCompactAxis,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
} from '../lib/format';

export type ChartMode = 'members' | 'composition';

interface TrendChartProps {
  series: UsageSeries;
  members?: MemberOverviewItem[];
  compact: boolean;
  allowMemberStack?: boolean;
  height?: number;
  onHoverBucket?: (bucket: SeriesBucket | null) => void;
}

export function TrendChart({
  series,
  members = [],
  compact,
  allowMemberStack = true,
  height = 176,
  onHoverBucket,
}: TrendChartProps) {
  const [mode, setMode] = useState<ChartMode>(allowMemberStack ? 'members' : 'composition');
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const effectiveMode: ChartMode = allowMemberStack && members.length > 0 ? mode : 'composition';

  const memberMap = useMemo(() => {
    const map = new Map<string, MemberOverviewItem>();
    for (const m of members) {
      map.set(String(m.id), m);
    }
    return map;
  }, [members]);

  // Stable stacking order: biggest overall member at bottom for clean visual anchoring.
  const memberOrder = useMemo(() => members.map((m) => String(m.id)), [members]);

  const maxTotal = useMemo(() => {
    let peak = 0;
    for (const b of series.buckets) {
      if (b.total_tokens > peak) peak = b.total_tokens;
    }
    return peak;
  }, [series.buckets]);

  const hovered = hoveredIdx !== null ? series.buckets[hoveredIdx] ?? null : null;

  const setHovered = (idx: number | null) => {
    setHoveredIdx(idx);
    onHoverBucket?.(idx !== null ? series.buckets[idx] ?? null : null);
  };

  const labelStep = useMemo(() => {
    const count = series.buckets.length;
    if (count <= 8) return 1;
    if (count <= 16) return 2;
    if (count <= 26) return 4;
    if (count <= 40) return 5;
    return Math.ceil(count / 7);
  }, [series.buckets.length]);

  const unitLabel =
    series.unit === 'hour' ? '按小时走势' : series.unit === 'week' ? '按周走势' : '按日走势';

  const hoveredMembers = useMemo(() => {
    if (!hovered) return [];
    return Object.entries(hovered.by_member)
      .filter(([, val]) => val > 0)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 4)
      .map(([id, tokens]) => ({
        id,
        name: memberMap.get(id)?.name ?? `#${id}`,
        color: memberMap.get(id)?.color ?? 'indigo',
        tokens,
      }));
  }, [hovered, memberMap]);

  return (
    <div className="space-y-3">
      {/* Chart Header & Dynamic Scrub Readout */}
      <div className="flex flex-wrap items-center justify-between gap-2 min-h-[26px]">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px]">
          {hovered ? (
            <>
              <span className="font-medium text-[var(--fg)] tabular-nums">{hovered.detail_label}</span>
              <span className="text-[var(--faint)]">·</span>
              <span className="font-semibold text-[var(--fg)] tabular-nums" title={formatExact(hovered.total_tokens)}>
                {formatTokens(hovered.total_tokens, compact)} Token
              </span>
              {effectiveMode === 'members' && hoveredMembers.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--muted)]">
                  {hoveredMembers.map((item) => (
                    <span key={item.id} className="inline-flex items-center gap-1 tabular-nums">
                      <span
                        className="w-2 h-2 rounded-full shrink-0"
                        style={{ backgroundColor: memberColorVar(item.color) }}
                      />
                      <span>{item.name}</span>
                      <span className="text-[var(--secondary)]">{formatTokens(item.tokens, compact)}</span>
                    </span>
                  ))}
                </div>
              ) : (
                <span className="text-[11.5px] text-[var(--muted)] tabular-nums">
                  {hovered.responses > 0
                    ? `${formatExact(hovered.responses)} 调用 · ${formatExact(hovered.tool_calls)} 工具 · 缓存 ${formatPercent(hovered.cache_share)}`
                    : '该时段无调用'}
                </span>
              )}
            </>
          ) : (
            <span className="text-[var(--muted)]">{unitLabel}（悬停柱条检视明细）</span>
          )}
        </div>

        {allowMemberStack && members.length > 0 && (
          <div className="inline-flex items-center p-0.5 rounded-lg bg-[var(--segment-track)] border border-[var(--line)]">
            <button
              type="button"
              onClick={() => setMode('members')}
              className={`px-2 py-0.5 rounded-[5px] text-[11.5px] transition-colors cursor-pointer ${
                effectiveMode === 'members'
                  ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium'
                  : 'text-[var(--muted)] hover:text-[var(--fg)]'
              }`}
            >
              按成员堆叠
            </button>
            <button
              type="button"
              onClick={() => setMode('composition')}
              className={`px-2 py-0.5 rounded-[5px] text-[11.5px] transition-colors cursor-pointer ${
                effectiveMode === 'composition'
                  ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium'
                  : 'text-[var(--muted)] hover:text-[var(--fg)]'
              }`}
            >
              入/出/缓构成
            </button>
          </div>
        )}
      </div>

      {/* Bar Plot Area */}
      {series.buckets.length === 0 ? (
        <div
          className="rounded-xl border border-dashed border-[var(--line)] flex items-center justify-center text-[12.5px] text-[var(--faint)]"
          style={{ height }}
        >
          当前时间范围暂无上报数据
        </div>
      ) : (
        <div className="relative pl-11 pr-1 select-none" onMouseLeave={() => setHovered(null)}>
          {/* Horizontal grid lines + Y-axis labels */}
          <div
            className="pointer-events-none absolute inset-y-0 left-0 right-1 flex flex-col justify-between pb-6"
            style={{ height: height + 24 }}
          >
            {[1, 0.5, 0].map((ratio) => (
              <div key={ratio} className="flex items-center gap-2">
                <span className="w-9 text-right text-[10.5px] text-[var(--faint)] tabular-nums shrink-0">
                  {maxTotal > 0 ? formatCompactAxis(maxTotal * ratio) : ratio === 0 ? '0' : ''}
                </span>
                <div
                  className={`flex-1 border-t ${
                    ratio === 0 ? 'border-[var(--line)]' : 'border-dashed border-[var(--separator)]'
                  }`}
                />
              </div>
            ))}
          </div>

          {/* Bars */}
          <div className="relative flex items-end gap-[3px] sm:gap-[5px]" style={{ height }}>
            {series.buckets.map((bucket, idx) => {
              const isHovered = hoveredIdx === idx;
              const dimmed = hoveredIdx !== null && !isHovered;
              const pct = maxTotal > 0 ? (bucket.total_tokens / maxTotal) * 100 : 0;

              let segments: { key: string; value: number; color: string }[] = [];
              if (bucket.total_tokens > 0) {
                if (effectiveMode === 'members') {
                  const orderedIds = [...memberOrder];
                  for (const key of Object.keys(bucket.by_member)) {
                    if (!orderedIds.includes(key)) orderedIds.push(key);
                  }
                  segments = orderedIds
                    .map((id) => ({
                      key: id,
                      value: bucket.by_member[id] ?? 0,
                      color: memberColorVar(memberMap.get(id)?.color),
                    }))
                    .filter((s) => s.value > 0);
                } else {
                  segments = [
                    { key: 'cache', value: bucket.cache_read_tokens, color: 'var(--tok-cache)' },
                    { key: 'input', value: bucket.input_tokens, color: 'var(--tok-input)' },
                    { key: 'output', value: bucket.output_tokens, color: 'var(--tok-output)' },
                  ].filter((s) => s.value > 0);
                }
              }

              return (
                <button
                  key={bucket.key}
                  type="button"
                  onMouseEnter={() => setHovered(idx)}
                  onFocus={() => setHovered(idx)}
                  onClick={() => setHovered(isHovered ? null : idx)}
                  aria-label={`${bucket.detail_label}: ${formatExact(bucket.total_tokens)} tokens`}
                  className="group relative flex-1 h-full flex flex-col justify-end items-center focus:outline-none cursor-pointer"
                >
                  {/* Hover column track highlight */}
                  <div
                    className={`absolute inset-x-[-1px] inset-y-0 rounded-md transition-colors ${
                      isHovered ? 'bg-[var(--hover)]' : ''
                    }`}
                  />

                  {/* Stacked bar */}
                  {bucket.total_tokens > 0 ? (
                    <div
                      className={`relative w-full max-w-[26px] rounded-t-[4px] overflow-hidden flex flex-col-reverse transition-all duration-300 ${
                        dimmed ? 'opacity-40' : 'opacity-100'
                      }`}
                      style={{
                        height: `${Math.max(pct, 2.5)}%`,
                      }}
                    >
                      {segments.map((seg) => (
                        <div
                          key={seg.key}
                          style={{
                            height: `${(seg.value / bucket.total_tokens) * 100}%`,
                            backgroundColor: seg.color,
                            minHeight: 1.5,
                          }}
                        />
                      ))}
                    </div>
                  ) : (
                    <div
                      className={`relative w-full max-w-[26px] h-[2px] rounded-full ${
                        bucket.is_future ? 'bg-[var(--separator)]/45' : 'bg-[var(--separator)]'
                      }`}
                    />
                  )}
                </button>
              );
            })}
          </div>

          {/* X-axis tick labels */}
          <div className="flex items-start gap-[3px] sm:gap-[5px] mt-1.5 h-4">
            {series.buckets.map((bucket, idx) => {
              const showLabel =
                idx === 0 ||
                idx === series.buckets.length - 1 ||
                (idx % labelStep === 0 && series.buckets.length - 1 - idx >= Math.ceil(labelStep / 2));
              return (
                <div key={bucket.key} className="flex-1 flex flex-col items-center min-w-0">
                  {showLabel && (
                    <span
                      className={`text-[10.5px] tabular-nums whitespace-nowrap ${
                        bucket.is_current ? 'text-[var(--accent)] font-medium' : 'text-[var(--faint)]'
                      }`}
                    >
                      {bucket.label}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
