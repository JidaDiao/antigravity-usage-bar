import { useEffect, useMemo, useState } from 'react';
import type { SeriesBucket, UsageSeries } from '../types/api';
import { SegmentedControl } from './ui/SegmentedControl';
import {
  formatCompactAxis,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
} from '../lib/format';

export type ChartStackMode = 'entity' | 'composition';

export interface StackEntityMeta {
  key: string;
  name: string;
  color: string;
}

interface TrendChartProps {
  series: UsageSeries;
  entities?: StackEntityMeta[];
  entityField?: 'by_user' | 'by_pool' | 'by_account';
  entityStackLabel?: string;
  compact: boolean;
  allowEntityStack?: boolean;
  height?: number;
  onHoverBucket?: (bucket: SeriesBucket | null) => void;
}

export function TrendChart({
  series,
  entities = [],
  entityField = 'by_user',
  entityStackLabel = '按使用人堆叠',
  compact,
  allowEntityStack = true,
  height = 176,
  onHoverBucket,
}: TrendChartProps) {
  const [mode, setMode] = useState<ChartStackMode>(allowEntityStack ? 'entity' : 'composition');
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  useEffect(() => {
    setHoveredIdx(null);
    onHoverBucket?.(null);
  }, [series, onHoverBucket]);

  const effectiveMode: ChartStackMode = allowEntityStack && entities.length > 0 ? mode : 'composition';

  const entityMap = useMemo(() => {
    const map = new Map<string, StackEntityMeta>();
    for (const e of entities) {
      map.set(e.key, e);
    }
    return map;
  }, [entities]);

  const entityOrder = useMemo(() => entities.map((e) => e.key), [entities]);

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

  // Re-run the grow-in whenever the scope changes, not on silent refreshes of the same scope.
  const animKey = `${series.unit}-${series.buckets[0]?.key ?? ''}-${series.buckets.length}-${effectiveMode}`;
  // Few buckets (e.g. early in the week) get chunkier bars instead of slivers in a wide void.
  const bucketCount = series.buckets.length;
  const barMaxWidth = bucketCount <= 7 ? 56 : bucketCount <= 14 ? 34 : bucketCount <= 31 ? 22 : 14;

  const legendItems = useMemo(() => {
    if (effectiveMode === 'composition') {
      return [
        { key: 'input', name: '输入', color: 'var(--tok-input)' },
        { key: 'output', name: '输出', color: 'var(--tok-output)' },
        { key: 'cache', name: '缓存', color: 'var(--tok-cache)' },
      ];
    }
    return entities.map((e) => ({ key: e.key, name: e.name, color: memberColorVar(e.color) }));
  }, [effectiveMode, entities]);

  const unitLabel =
    series.unit === 'hour' ? '按小时走势' : series.unit === 'week' ? '按周走势' : '按日走势';

  const hoveredEntities = useMemo(() => {
    if (!hovered) return [];
    const mapObj = hovered[entityField] ?? {};
    return Object.entries(mapObj)
      .filter(([, val]) => val > 0)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 4)
      .map(([key, tokens]) => ({
        key,
        name:
          entityMap.get(key)?.name ??
          (key === 'unassigned' ? '待分配' : `#${key}`),
        color:
          entityMap.get(key)?.color ??
          (key === 'unassigned' ? 'amber' : 'indigo'),
        tokens,
      }));
  }, [hovered, entityField, entityMap]);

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
              {effectiveMode === 'entity' && hoveredEntities.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--muted)]">
                  {hoveredEntities.map((item) => (
                    <span key={item.key} className="inline-flex items-center gap-1 tabular-nums">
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
            <span className="text-[var(--muted)]">{unitLabel} · 悬停或点按柱子查看当天明细</span>
          )}
        </div>

        {allowEntityStack && entities.length > 0 && (
          <SegmentedControl
            size="sm"
            ariaLabel="堆叠方式"
            options={[
              { key: 'entity', label: entityStackLabel },
              { key: 'composition', label: '入 / 出 / 缓' },
            ]}
            value={effectiveMode}
            onChange={(key) => setMode(key as ChartStackMode)}
          />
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
                <span className="w-9 text-right text-[11px] text-[var(--faint)] tabular-nums shrink-0">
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
          <div key={animKey} className="relative flex items-end gap-[3px] sm:gap-[6px]" style={{ height }}>
            {series.buckets.map((bucket, idx) => {
              const isHovered = hoveredIdx === idx;
              const dimmed = hoveredIdx !== null && !isHovered;
              const pct = maxTotal > 0 ? (bucket.total_tokens / maxTotal) * 100 : 0;

              let segments: { key: string; value: number; color: string }[] = [];
              if (bucket.total_tokens > 0) {
                if (effectiveMode === 'entity') {
                  const mapObj = bucket[entityField] ?? {};
                  const orderedKeys = [...entityOrder];
                  for (const key of Object.keys(mapObj)) {
                    if (!orderedKeys.includes(key)) orderedKeys.push(key);
                  }
                  segments = orderedKeys
                    .map((key) => ({
                      key,
                      value: mapObj[key] ?? 0,
                      color: memberColorVar(
                        entityMap.get(key)?.color ?? (key === 'unassigned' ? 'amber' : 'indigo')
                      ),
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
                  <div
                    className={`absolute inset-x-[-1px] inset-y-0 rounded-[8px] transition-colors duration-200 ${
                      isHovered ? 'bg-[var(--hover)]' : ''
                    }`}
                  />
                  {bucket.total_tokens > 0 ? (
                    <div
                      className={`bar-grow relative w-full rounded-t-[6px] rounded-b-[2px] overflow-hidden flex flex-col-reverse gap-[1.5px] transition-[opacity,height] duration-300 ${
                        dimmed ? 'opacity-35' : 'opacity-100'
                      }`}
                      style={{
                        height: `${Math.max(pct, 2.5)}%`,
                        maxWidth: barMaxWidth,
                        ['--i' as string]: idx,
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
                      style={{ maxWidth: barMaxWidth }}
                      className={`relative w-full h-[2px] rounded-full ${
                        bucket.is_future ? 'bg-[var(--separator)]/45' : 'bg-[var(--separator)]'
                      }`}
                    />
                  )}
                </button>
              );
            })}
          </div>

          {/* X-axis tick labels */}
          <div className="flex items-start gap-[3px] sm:gap-[6px] mt-2 h-4">
            {series.buckets.map((bucket, idx) => {
              const showLabel =
                idx === 0 ||
                idx === series.buckets.length - 1 ||
                (idx % labelStep === 0 && series.buckets.length - 1 - idx >= Math.ceil(labelStep / 2));
              return (
                <div key={bucket.key} className="flex-1 flex flex-col items-center min-w-0">
                  {showLabel && (
                    <span
                      className={`text-[11px] tabular-nums whitespace-nowrap ${
                        bucket.is_current ? 'text-[var(--fg)] font-semibold' : 'text-[var(--faint)]'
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

      {series.buckets.length > 0 && legendItems.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 pl-11 text-[12px] text-[var(--muted)]">
          {legendItems.map((item) => (
            <span key={item.key} className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-[3px]" style={{ backgroundColor: item.color }} />
              {item.name}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
