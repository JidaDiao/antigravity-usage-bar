import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertTriangle, Cpu, Info, Layers, MonitorCheck, Users, Wallet } from 'lucide-react';
import type { OverviewResponse, SeriesBucket, ViewMode } from '../types/api';
import {
  formatCurrency,
  formatExact,
  formatMultiCurrency,
  formatPercent,
  formatTokens,
} from '../lib/format';
import { TrendChart, type StackEntityMeta } from './TrendChart';
import { AnimatedNumber } from './ui/AnimatedNumber';
import { formatDurationZh } from '../lib/quota';
import { FamilyDot } from './ui/FamilyShareDots';
import { familyLabel, formatCycleDateShanghai, projectBucket, sortFamilies } from '../lib/cycle';

interface OverviewHeroProps {
  data: OverviewResponse;
  viewMode: ViewMode;
  compact: boolean;
  nowMs: number;
  onToggleCompact: () => void;
}

const cycleChip = 'inline-flex items-center gap-1.5 h-6 px-2.5 rounded-full bg-[var(--bg-tint)] text-[11.5px] text-[var(--muted)] whitespace-nowrap shrink-0';

const RANGE_TITLE: Record<string, string> = {
  cycle: '本期',
  '5h': '近 5 小时',
  '24h': '近 24 小时',
  today: '今天',
  week: '本周',
  '7d': '近 7 天',
  '30d': '近 30 天',
  month: '本月',
  all: '全部时间',
  custom: '自定义区间',
};

function StatTile({
  icon,
  label,
  value,
  sub,
  title,
}: {
  icon: ReactNode;
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  title?: string;
}) {
  return (
    <div className="rounded-[14px] bg-[var(--bg-tint)] px-3.5 py-3 min-w-0" title={title}>
      <div className="flex items-center gap-1.5 text-[12px] text-[var(--muted)]">
        {icon}
        <span className="truncate">{label}</span>
      </div>
      <div className="mt-1.5 text-[18px] font-semibold text-[var(--fg)] tabular-nums leading-snug break-words">{value}</div>
      {sub && <div className="mt-0.5 text-[11.5px] text-[var(--faint)] truncate">{sub}</div>}
    </div>
  );
}

export function OverviewHero({ data, viewMode, compact, nowMs, onToggleCompact }: OverviewHeroProps) {
  const [scrubBucket, setScrubBucket] = useState<SeriesBucket | null>(null);

  const cycleMeta = useMemo(() => {
    if (data.range.key !== 'cycle') return null;
    const entries = data.pools.flatMap((pool) =>
      sortFamilies(pool.weekly_quota?.buckets ?? []).map((bucket) => {
        const b = projectBucket(bucket, nowMs);
        const start = formatCycleDateShanghai(b.cycle_start);
        const reset = formatCycleDateShanghai(b.reset_time);
        const status = b.cycle_state === 'active' ? (start ? `${start} 起` : '本期起点未知')
          : b.cycle_state === 'reset_idle' ? '已刷新 · 暂未消耗'
          : b.cycle_state === 'exhausted' ? '已用完' : '按自然周';
        const detail = [start && `${start} 起`, reset && `${reset} 重置`,
          b.cycle_state !== 'active' && status, b.cycle_state !== 'calendar_week' && `已用 ${formatPercent(b.used_fraction)}`];
        return {
          key: `${pool.id}-${b.family}`, pool: pool.name, family: b.family, state: b.cycle_state,
          start: Date.parse(b.cycle_start), reset: Date.parse(b.reset_time ?? ''), status,
          title: `${pool.name} · ${familyLabel(b.family)}：${detail.filter(Boolean).join(' · ')}`,
        };
      })
    );
    const starts = entries.map((e) => e.start);
    const uniform = entries.length > 0 && entries.every((e) => e.state === 'active' && e.reset === entries[0].reset)
      && Math.max(...starts) - Math.min(...starts) <= 600_000;
    const start = formatCycleDateShanghai(uniform ? new Date(Math.min(...starts)).toISOString() : data.range.cycle_start);
    const base = start ? `${start} 起` : '本期起点未知';
    if (data.range.cycle_source === 'calendar_week' && entries.every((e) => e.state === 'calendar_week')) {
      return { text: `${base} · 按自然周统计`, chip: '暂无实时周额度，按自然周一 00:00 起算' };
    }
    const reset = entries.length ? Math.min(...entries.map((e) => e.reset).filter((t) => t > nowMs))
      : Date.parse(data.range.cycle_reset_at ?? '');
    const duration = formatDurationZh((reset - nowMs) / 1000);
    if (entries.length && !uniform) {
      return { text: `各模型族独立起算${duration ? ` · 最近一次重置 ${duration}后` : ''}`, entries };
    }
    const resetLabel = duration ? formatCycleDateShanghai(new Date(reset).toISOString()) : null;
    return { text: `${base}${duration ? ` · ${duration}后重置（${resetLabel}）` : reset <= nowMs ? ' · 已到重置时间，等待新周期数据' : ''}` };
  }, [data, nowMs]);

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

  const legend = [
    { key: 'in', label: '输入', value: activeTotals.input_tokens, color: 'var(--tok-input)', hint: '非缓存输入' },
    { key: 'out', label: '输出', value: activeTotals.output_tokens, color: 'var(--tok-output)', hint: '模型输出' },
    {
      key: 'cache',
      label: '缓存',
      value: activeTotals.cache_read_tokens,
      color: 'var(--tok-cache)',
      hint: '缓存读取 · 命中率 = 缓存 ÷ (输入 + 缓存)',
    },
  ];

  return (
    <section className="panel-card p-5 sm:p-6 space-y-6 anim-rise" style={{ ['--i' as string]: 2 }}>
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-6">
        <div className="space-y-4 flex-1 min-w-0">
          <div>
            <h2 className="section-title">
              {scrubBucket ? scrubBucket.detail_label : `${RANGE_TITLE[data.range.key] ?? ''}全组用量`}
            </h2>
            <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <button
                type="button"
                onClick={onToggleCompact}
                className="num-display text-[44px] sm:text-[52px] leading-none font-semibold text-[var(--fg)] cursor-pointer text-left hover:opacity-80 transition-opacity"
                title={`精确值：${formatExact(activeTotals.total_tokens)} Token（点击切换显示格式）`}
              >
                {scrubBucket ? (
                  formatTokens(activeTotals.total_tokens, compact)
                ) : (
                  <AnimatedNumber value={activeTotals.total_tokens} format={(v) => formatTokens(v, compact)} flashOnChange />
                )}
              </button>
              <span className="text-[14px] text-[var(--muted)]">Token</span>
            </div>
            <p className="mt-1.5 text-[12.5px] text-[var(--faint)] tabular-nums">
              {scrubBucket
                ? '在走势图上移开鼠标即可回到区间合计'
                : data.range.key === 'cycle'
                ? cycleMeta?.text
                : `${data.range.from} ~ ${data.range.to}`}
            </p>
            {!scrubBucket && cycleMeta?.entries && (
              <div className="scroll-rail mt-2 flex flex-nowrap sm:flex-wrap gap-1.5 pr-7 sm:pr-0" tabIndex={0} aria-label="各模型族周期">
                {cycleMeta.entries.slice(0, cycleMeta.entries.length > 4 ? 3 : 4).map((e) => (
                  <span key={e.key} title={e.title} className={cycleChip}>
                    <FamilyDot family={e.family} />
                    {data.pools.length > 1 && <><span className="max-w-[8em] truncate">{e.pool}</span> · </>}
                    {familyLabel(e.family, true)} ·
                    <span className={e.state === 'exhausted' ? 'text-[var(--red)]' : undefined}>{e.status}</span>
                  </span>
                ))}
                {cycleMeta.entries.length > 4 && (
                  <span className={cycleChip} title={cycleMeta.entries.map((e) => e.title).join('\n')}>
                    +{cycleMeta.entries.length - 3}
                  </span>
                )}
              </div>
            )}
            {!scrubBucket && cycleMeta?.chip && (
              <span
                className="mt-2 inline-flex items-center gap-1.5 h-6 px-2.5 rounded-full bg-[var(--bg-tint)] text-[11.5px] text-[var(--muted)]"
              >
                <Info className="w-3 h-3 text-[var(--faint)]" aria-hidden="true" />
                {cycleMeta.chip}
              </span>
            )}
          </div>

          {/* Input / Output / Cache composition */}
          <div className="space-y-2.5 max-w-[620px]">
            <div className="h-2.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden flex gap-[2px]">
              {total > 0 && (
                <>
                  <div className="h-full rounded-l-full fill-transition" style={{ width: `${inputPct}%`, backgroundColor: 'var(--tok-input)' }} />
                  <div className="h-full fill-transition" style={{ width: `${outputPct}%`, backgroundColor: 'var(--tok-output)' }} />
                  <div className="h-full rounded-r-full fill-transition" style={{ width: `${cachePct}%`, backgroundColor: 'var(--tok-cache)' }} />
                </>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[12.5px] text-[var(--muted)] tabular-nums">
              {legend.map((item) => (
                <span key={item.key} className="inline-flex items-center gap-1.5" title={`${item.hint} ${formatExact(item.value)}`}>
                  <span className="w-2 h-2 rounded-full" style={{ backgroundColor: item.color }} />
                  {item.label}
                  <strong className="font-semibold text-[var(--secondary)]">{formatTokens(item.value, compact)}</strong>
                  {item.key === 'cache' && activeTotals.cache_share !== null && (
                    <span className="text-[var(--faint)]">· 命中 {formatPercent(activeTotals.cache_share)}</span>
                  )}
                </span>
              ))}
            </div>
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-[var(--muted)] tabular-nums">
              <Cpu className="w-3.5 h-3.5 text-[var(--faint)]" />
              <span>{formatExact(activeTotals.responses)} 次模型调用</span>
              <span className="text-[var(--faint)]">·</span>
              <span>{formatExact(activeTotals.tool_calls)} 次工具调用</span>
              {activeTotals.user_prompts > 0 && (
                <>
                  <span className="text-[var(--faint)]">·</span>
                  <span>提问 {formatExact(activeTotals.user_prompts)} 次</span>
                </>
              )}
            </p>
          </div>
        </div>

        {/* Fleet / pool / budget tiles */}
        <div className="grid grid-cols-2 gap-2.5 lg:w-[340px] shrink-0">
          <StatTile
            icon={<MonitorCheck className="w-3.5 h-3.5 text-[var(--green)]" />}
            label="在线设备"
            value={
              <>
                {data.fleet.online_device_count}
                <span className="text-[13px] font-normal text-[var(--faint)]"> / {data.fleet.device_count}</span>
              </>
            }
          />
          <StatTile
            icon={<Users className="w-3.5 h-3.5 text-[var(--accent)]" />}
            label="活跃使用人"
            value={
              <>
                {data.fleet.active_user_count}
                <span className="text-[13px] font-normal text-[var(--faint)]"> / {data.fleet.user_count} 人</span>
              </>
            }
          />
          <StatTile
            icon={<Layers className="w-3.5 h-3.5 text-[var(--fam-gemini)]" />}
            label="订阅池 · 账号"
            value={
              <>
                {data.fleet.pool_count}
                <span className="text-[13px] font-normal text-[var(--faint)]"> 池 · {data.fleet.account_count} 号</span>
              </>
            }
          />
          {hasPlanCost || isMixedCurrencyPools ? (
            <StatTile
              icon={<Wallet className="w-3.5 h-3.5 text-[var(--amber)]" />}
              label="月费 AA"
              title={
                data.range.key !== 'month'
                  ? 'AA 分摊按所选时间范围的池内占比实时估算，月底结账建议切换到「本月」'
                  : '按本月各订阅池内占比独立核算'
              }
              value={
                <span className="text-[16px]">
                  {isMixedCurrencyPools
                    ? formatMultiCurrency(totalByCurrencyMap)
                    : formatCurrency(data.group.monthly_plan_cost, data.group.cost_currency)}
                </span>
              }
              sub={
                isMixedCurrencyPools
                  ? idlePoolTotal > 0
                    ? `分币种核算 · ${idlePoolTotal} 池闲置`
                    : '按池分币种核算'
                  : data.group.cost_source === 'pools'
                  ? unallocatedTotal > 0 && data.group.allocated_plan_cost != null
                    ? `已分摊 ${formatCurrency(data.group.allocated_plan_cost, data.group.cost_currency)}`
                    : '按各订阅池核算'
                  : data.group.cost_split_mode === 'weighted_usage'
                  ? '按加权消耗分摊'
                  : '按总 Token 分摊'
              }
            />
          ) : (
            <StatTile
              icon={<Wallet className="w-3.5 h-3.5 text-[var(--faint)]" />}
              label="月费 AA"
              value={<span className="text-[14px] font-medium text-[var(--muted)]">未设置</span>}
              sub="在管理中给订阅池填写月费"
            />
          )}
        </div>
      </div>

      {groupQuota && (
        <div
          className={`rounded-[14px] px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 ${
            groupQuota.level === 'exceeded'
              ? 'bg-[var(--red-soft)]'
              : groupQuota.level === 'warning'
              ? 'bg-[var(--amber-soft)]'
              : 'bg-[var(--bg-tint)]'
          }`}
        >
          <div className="flex items-center gap-2 text-[12.5px]">
            {groupQuota.level !== 'ok' && (
              <AlertTriangle
                className={`w-4 h-4 shrink-0 ${groupQuota.level === 'exceeded' ? 'text-[var(--red)]' : 'text-[var(--amber)]'}`}
              />
            )}
            <span className="text-[var(--secondary)] font-semibold">全组本月警戒线</span>
            <span className="text-[var(--muted)] tabular-nums">
              {formatTokens(groupQuota.used, compact)} / {formatTokens(groupQuota.limit, compact)} · {formatPercent(groupQuota.ratio)}
            </span>
          </div>
          <div className="w-full sm:w-48 h-2 rounded-full bg-[var(--segment-track)] overflow-hidden">
            <div
              className="h-full rounded-full fill-transition"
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

      <div className="border-t border-[var(--separator)] pt-5">
        <TrendChart
          series={data.series}
          entities={stackEntities}
          entityField={viewMode === 'pools' ? 'by_pool' : 'by_user'}
          entityStackLabel={viewMode === 'pools' ? '按订阅池' : '按使用人'}
          compact={compact}
          allowEntityStack
          onHoverBucket={setScrubBucket}
        />
      </div>
    </section>
  );
}
