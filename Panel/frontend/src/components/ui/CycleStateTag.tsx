import { Calculator, History, Lock } from 'lucide-react';
import { formatCycleDateShanghai, formatPreviousCycle } from '../../lib/cycle';
import { formatCurrency, formatExact, formatTokens } from '../../lib/format';
import type { CycleState, PreviousCycleSummary, WeeklyQuotaBucketBreakdown } from '../../types/api';

const tags = {
  reset_idle: ['已刷新', 'bg-[var(--green-soft)] text-[var(--green)]'],
  exhausted: ['已用完', 'bg-[var(--red-soft)] text-[var(--red)]'],
  calendar_week: ['按自然周', 'bg-[var(--segment-track)] text-[var(--secondary)]'],
};

export function CycleStateTag({ state }: { state: CycleState }) {
  if (state === 'active') return null;
  const [label, tone] = tags[state];
  return <span className={`inline-flex items-center h-5 px-1.5 rounded-md text-[11px] font-semibold shrink-0 ${tone}`}>{label}</span>;
}

export function PreviousCycle({ prev, compact }: { prev: PreviousCycleSummary; compact: boolean }) {
  const { text, title } = formatPreviousCycle(prev, compact);
  return <span className="truncate text-[var(--faint)]" title={title}>{text}</span>;
}

export function SampleHint() {
  return <span className="text-[var(--faint)] font-normal" title="已用不足 5%，满周估算波动较大">· 样本少</span>;
}

export function CycleReading({ bucket: b, compact, tank = false }: {
  bucket: WeeklyQuotaBucketBreakdown;
  compact: boolean;
  tank?: boolean;
}) {
  const time = formatCycleDateShanghai(b.exhausted_at);
  const value = 'font-semibold text-[var(--fg)]';
  const muted = 'font-medium text-[var(--secondary)]';
  const row = 'flex flex-wrap items-center gap-x-1.5 gap-y-0.5 min-w-0 text-[12px] text-[var(--muted)] tabular-nums';
  const line = tank ? row : `${row} pt-1 border-t border-[var(--separator)]/70`;
  switch (b.cycle_state) {
    case 'calendar_week':
      return <div className={row}>暂无实时周额度 · 按自然周一 00:00 起算</div>;
    case 'reset_idle':
      if (!tank && !b.previous_cycle) return null;
      return (
        <div className={line}>
          {tank ? <span>暂未消耗{b.previous_cycle && ' ·'}</span> : <History className="w-3 h-3 text-[var(--faint)]" />}
          {b.previous_cycle && <PreviousCycle prev={b.previous_cycle} compact={compact} />}
        </div>
      );
    case 'exhausted':
      return (
        <div className={line} title={time ? `本期于 ${time} 用完，统计锁定在用完时刻` : undefined}>
          {!tank && <><Lock className="w-3 h-3 text-[var(--red)]" />本期已用完 · </>}
          实耗 <strong className={value}>{formatTokens(b.cycle_tokens, compact)} Token</strong> ·
          <strong className={value}>{formatCurrency(b.cycle_api_cost_usd, 'USD')}</strong>
          {time && <span>· {time} 用完</span>}
        </div>
      );
    default:
      if (b.estimated_full_week_tokens == null) return null;
      return (
        <div className={line}>
          {!tank && <Calculator className="w-3 h-3 text-[var(--accent)]" />}
          满周估
          <strong className={b.low_confidence ? muted : value} title={`${formatExact(b.estimated_full_week_tokens)} Token`}>
            ≈ {formatTokens(b.estimated_full_week_tokens, compact)} Token
          </strong>
          {b.estimated_full_week_api_cost_usd != null && (
            <>· <strong className={b.low_confidence ? muted : 'font-semibold text-[var(--accent)]'}>
              ≈ {formatCurrency(b.estimated_full_week_api_cost_usd, 'USD')}
            </strong></>
          )}
          {b.low_confidence && <SampleHint />}
          {!tank && <span className="text-[var(--faint)]">（已用 {formatTokens(b.cycle_tokens, compact)} / {formatCurrency(b.cycle_api_cost_usd, 'USD')}）</span>}
        </div>
      );
  }
}
