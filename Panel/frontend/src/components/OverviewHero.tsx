import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, Cpu, Layers, MonitorCheck, Users, Wallet } from 'lucide-react';
import type { OverviewResponse, SeriesBucket, ViewMode } from '../types/api';
import {
  formatCurrency,
  formatExact,
  formatMultiCurrency,
  formatPercent,
  formatTokens,
} from '../lib/format';
import { TrendChart, type StackEntityMeta } from './TrendChart';

interface OverviewHeroProps {
  data: OverviewResponse;
  viewMode: ViewMode;
  compact: boolean;
  onToggleCompact: () => void;
}

export function OverviewHero({ data, viewMode, compact, onToggleCompact }: OverviewHeroProps) {
  const [scrubBucket, setScrubBucket] = useState<SeriesBucket | null>(null);

  useEffect(() => {
    setScrubBucket(null);
  }, [data.range.key, data.range.from, data.range.to, data.source]);

  const activeTotals = scrubBucket ?? data.overall;
  const total = activeTotals.total_tokens;
  const inputPct = total > 0 ? (activeTotals.input_tokens / total) * 100 : 0;
  const outputPct = total > 0 ? (activeTotals.output_tokens / total) * 100 : 0;
  const cachePct = total > 0 ? (activeTotals.cache_read_tokens / total) * 100 : 0;

  const groupQuota = data.group.group_monthly_quota;
  const hasPlanCost = data.group.monthly_plan_cost !== null && data.group.monthly_plan_cost > 0;
  const isMixedCurrencyPools = data.group.cost_source === 'mixed_currency';
  const costsByCurrency = data.group.costs_by_currency ?? {};
  const totalByCurrencyMap = Object.fromEntries(
    Object.entries(costsByCurrency).map(([curr, info]) => [curr, info.total])
  );
  const idlePoolTotal = Object.values(costsByCurrency).reduce((acc, info) => acc + info.idle_pool_count, 0);
  const unallocatedTotal = Object.values(costsByCurrency).reduce((acc, info) => acc + info.unallocated, 0);

  const stackEntities = useMemo<StackEntityMeta[]>(() => {
    if (viewMode === 'pools') {
      const items: StackEntityMeta[] = data.pools.map((p) => ({
        key: String(p.id),
        name: p.name,
        color: p.color,
      }));
      if (data.unassigned_pool && data.unassigned_pool.usage.total_tokens > 0) {
        items.push({ key: 'unassigned', name: '待归池账号', color: 'amber' });
      }
      return items;
    }
    const items: StackEntityMeta[] = data.users.map((u) => ({
      key: String(u.id),
      name: u.name,
      color: u.color,
    }));
    if (data.unassigned_devices && data.unassigned_devices.usage.total_tokens > 0) {
      items.push({ key: 'unassigned', name: '待分配设备', color: 'amber' });
    }
    return items;
  }, [viewMode, data.users, data.pools, data.unassigned_devices, data.unassigned_pool]);

  return (
    <section className="panel-card p-5 sm:p-6 space-y-5">
      {/* Top Hero Row */}
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-5">
        <div className="space-y-3 flex-1 min-w-0">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <button
              type="button"
              onClick={onToggleCompact}
              className="text-[36px] sm:text-[42px] leading-none font-semibold tracking-tight tabular-nums text-[var(--fg)] hover:opacity-85 transition-opacity cursor-pointer text-left"
              title={`精确值：${formatExact(activeTotals.total_tokens)} Token（点击切换显示格式）`}
            >
              {formatTokens(activeTotals.total_tokens, compact)}
            </button>
            <span className="text-[13px] text-[var(--muted)]">
              {scrubBucket ? scrubBucket.detail_label : `${data.range.from} ~ ${data.range.to} · 全组总 Token`}
            </span>
          </div>

          {/* Input / Output / Cache stacked bar */}
          <div className="space-y-2 max-w-[660px]">
            <div className="h-2.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden flex">
              {total > 0 && (
                <>
                  <div
                    className="h-full transition-all duration-300"
                    style={{ width: `${inputPct}%`, backgroundColor: 'var(--tok-input)' }}
                    title={`输入：${formatExact(activeTotals.input_tokens)}`}
                  />
                  <div
                    className="h-full transition-all duration-300"
                    style={{ width: `${outputPct}%`, backgroundColor: 'var(--tok-output)' }}
                    title={`输出：${formatExact(activeTotals.output_tokens)}`}
                  />
                  <div
                    className="h-full transition-all duration-300"
                    style={{ width: `${cachePct}%`, backgroundColor: 'var(--tok-cache)' }}
                    title={`缓存读取：${formatExact(activeTotals.cache_read_tokens)}`}
                  />
                </>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
              <span
                className="inline-flex items-center gap-1.5"
                title={`非缓存输入 ${formatExact(activeTotals.input_tokens)}`}
              >
                <span className="w-2 h-2 rounded-full bg-[var(--tok-input)]" />
                输入
                <strong className="font-medium text-[var(--secondary)]">
                  {formatTokens(activeTotals.input_tokens, compact)}
                </strong>
              </span>
              <span
                className="inline-flex items-center gap-1.5"
                title={`输出 ${formatExact(activeTotals.output_tokens)}`}
              >
                <span className="w-2 h-2 rounded-full bg-[var(--tok-output)]" />
                输出
                <strong className="font-medium text-[var(--secondary)]">
                  {formatTokens(activeTotals.output_tokens, compact)}
                </strong>
              </span>
              <span
                className="inline-flex items-center gap-1.5"
                title={`缓存读取 ${formatExact(activeTotals.cache_read_tokens)} · 缓存占输入 = 缓存 ÷ (输入 + 缓存)`}
              >
                <span className="w-2 h-2 rounded-full bg-[var(--tok-cache)]" />
                缓存
                <strong className="font-medium text-[var(--secondary)]">
                  {formatTokens(activeTotals.cache_read_tokens, compact)}
                </strong>
                {activeTotals.cache_share !== null && (
                  <span className="text-[var(--faint)]">
                    · 命中 {formatPercent(activeTotals.cache_share)}
                  </span>
                )}
              </span>
            </div>
          </div>

          {/* Secondary Telemetry Pills */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 pt-0.5 text-[12px] text-[var(--muted)] tabular-nums">
            <span className="inline-flex items-center gap-1.5">
              <Cpu className="w-3.5 h-3.5 text-[var(--faint)]" />
              <span>{formatExact(activeTotals.responses)} 次模型调用</span>
              <span className="text-[var(--faint)]">·</span>
              <span>{formatExact(activeTotals.tool_calls)} 次工具调用</span>
              {activeTotals.user_prompts > 0 && (
                <>
                  <span className="text-[var(--faint)]">·</span>
                  <span>提问 {formatExact(activeTotals.user_prompts)}</span>
                </>
              )}
            </span>
          </div>
        </div>

        {/* Right Fleet + Pool + Budget Strip */}
        <div className="flex flex-wrap sm:flex-nowrap lg:flex-col gap-2 lg:w-[270px] shrink-0">
          <div className="flex-1 rounded-xl border border-[var(--separator)] bg-[var(--bg)]/55 px-3.5 py-2 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
              <MonitorCheck className="w-4 h-4 text-[var(--green)]" />
              <span>在线设备</span>
            </div>
            <div className="text-right tabular-nums">
              <span className="text-[15px] font-semibold text-[var(--fg)]">
                {data.fleet.online_device_count}
              </span>
              <span className="text-[12px] text-[var(--faint)]"> / {data.fleet.device_count}</span>
            </div>
          </div>

          <div className="flex-1 rounded-xl border border-[var(--separator)] bg-[var(--bg)]/55 px-3.5 py-2 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
              <Users className="w-4 h-4 text-[var(--accent)]" />
              <span>活跃使用人</span>
            </div>
            <div className="text-right tabular-nums">
              <span className="text-[15px] font-semibold text-[var(--fg)]">
                {data.fleet.active_user_count}
              </span>
              <span className="text-[12px] text-[var(--faint)]"> / {data.fleet.user_count} 人</span>
            </div>
          </div>

          <div className="flex-1 rounded-xl border border-[var(--separator)] bg-[var(--bg)]/55 px-3.5 py-2 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
              <Layers className="w-4 h-4 text-[var(--fam-gemini)]" />
              <span>主账号池 / 账号</span>
            </div>
            <div className="text-right tabular-nums">
              <span className="text-[15px] font-semibold text-[var(--fg)]">
                {data.fleet.pool_count}
              </span>
              <span className="text-[12px] text-[var(--faint)]"> 池 · {data.fleet.account_count} 号</span>
            </div>
          </div>

          {(hasPlanCost || isMixedCurrencyPools) && (
            <div
              className="flex-1 rounded-xl border border-[var(--separator)] bg-[var(--bg)]/55 px-3.5 py-2 flex items-center justify-between gap-3"
              title={
                data.range.key !== 'month'
                  ? 'AA 分摊当前按所选时间范围的池内占比实时估算，月底结账建议切换至「本月」视图'
                  : '按本月各订阅池内占比独立核算 AA'
              }
            >
              <div className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
                <Wallet className="w-4 h-4 text-[var(--amber)]" />
                <span>月费 AA</span>
              </div>
              <div className="text-right tabular-nums min-w-0">
                {isMixedCurrencyPools ? (
                  <>
                    <span className="text-[13px] font-semibold text-[var(--fg)] block truncate">
                      {formatMultiCurrency(totalByCurrencyMap)}
                    </span>
                    <span className="block text-[10.5px] text-[var(--faint)]">
                      {idlePoolTotal > 0 ? `分币种核算 · ${idlePoolTotal} 池当期闲置` : '按各池分币种独立核算'}
                    </span>
                  </>
                ) : (
                  <>
                    <span className="text-[14px] font-semibold text-[var(--fg)]">
                      {formatCurrency(data.group.monthly_plan_cost, data.group.cost_currency)}
                    </span>
                    <span className="block text-[10.5px] text-[var(--faint)]">
                      {data.group.cost_source === 'pools'
                        ? unallocatedTotal > 0 && data.group.allocated_plan_cost !== undefined && data.group.allocated_plan_cost !== null
                          ? `已分摊 ${formatCurrency(data.group.allocated_plan_cost, data.group.cost_currency)} · ${idlePoolTotal} 池闲置`
                          : '按各主账号池分别核算'
                        : data.group.cost_split_mode === 'weighted_usage'
                        ? '按加权消耗分摊'
                        : '按总 Token 分摊'}
                    </span>
                  </>
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Group Monthly Quota Banner */}
      {groupQuota && (
        <div
          className={`rounded-xl border px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 ${
            groupQuota.level === 'exceeded'
              ? 'border-[var(--red)]/35 bg-[var(--red-soft)]'
              : groupQuota.level === 'warning'
              ? 'border-[var(--amber)]/35 bg-[var(--amber-soft)]'
              : 'border-[var(--separator)] bg-[var(--bg)]/50'
          }`}
        >
          <div className="flex items-center gap-2 text-[12px]">
            {groupQuota.level !== 'ok' && (
              <AlertTriangle
                className={`w-4 h-4 shrink-0 ${
                  groupQuota.level === 'exceeded' ? 'text-[var(--red)]' : 'text-[var(--amber)]'
                }`}
              />
            )}
            <span className="text-[var(--secondary)] font-medium">全组本月警戒进度</span>
            <span className="text-[var(--muted)] tabular-nums">
              {formatTokens(groupQuota.used, compact)} / {formatTokens(groupQuota.limit, compact)}（
              {formatPercent(groupQuota.ratio)}）
            </span>
          </div>
          <div className="w-full sm:w-44 h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
            <div
              className="h-full rounded-full transition-all duration-300"
              style={{
                width: `${Math.min(groupQuota.ratio * 100, 100)}%`,
                backgroundColor:
                  groupQuota.level === 'exceeded'
                    ? 'var(--red)'
                    : groupQuota.level === 'warning'
                    ? 'var(--amber)'
                    : 'var(--accent)',
              }}
            />
          </div>
        </div>
      )}

      <div className="border-t border-[var(--separator)] pt-4">
        <TrendChart
          series={data.series}
          entities={stackEntities}
          entityField={viewMode === 'pools' ? 'by_pool' : 'by_user'}
          entityStackLabel={viewMode === 'pools' ? '按主账号池堆叠' : '按使用人堆叠'}
          compact={compact}
          allowEntityStack
          onHoverBucket={setScrubBucket}
        />
      </div>
    </section>
  );
}
