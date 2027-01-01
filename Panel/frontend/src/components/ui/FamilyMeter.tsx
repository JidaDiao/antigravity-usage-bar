import { familyLabel, sortFamilies } from '../../lib/cycle';
import { memberColorVar } from '../../lib/format';
import { formatQuotaPercent, type FairShareReference } from '../../lib/quota';
import type { CycleState, UserPoolWeeklyFamilyItem, WeeklyQuotaBucketBreakdown } from '../../types/api';
import { FairShareTick } from './FairShareTick';
import { FamilyDot } from './FamilyShareDots';
import { computeQuotaBarSegments, QuotaShareBar } from './QuotaShareBar';

type Item = UserPoolWeeklyFamilyItem | (WeeklyQuotaBucketBreakdown & { cycle_state: CycleState });

export function hasQuotaTrack(state?: CycleState) {
  return state !== 'reset_idle' && state !== 'calendar_week';
}

export function remainingTone(remainingPct: number, idle: boolean) {
  if (idle) return 'text-[var(--green)]';
  if (remainingPct <= 20) return 'text-[var(--red)]';
  if (remainingPct <= 40) return 'text-[var(--amber)]';
  return 'text-[var(--fg)]';
}

export function FamilyMeter({ items, fairShare, color, drawer = false }: {
  items: Item[];
  fairShare: FairShareReference | null;
  color: string;
  drawer?: boolean;
}) {
  return (
    <div className={`grid grid-cols-1 gap-x-4 gap-y-1 ${drawer ? '' : 'sm:grid-cols-2'}`}>
      {sortFamilies(items).map((item) => {
        const state = item.cycle_state;
        const idle = state === 'reset_idle';
        const exhausted = state === 'exhausted';
        const used = idle ? 0 : exhausted ? 1 : item.used_fraction;
        const remaining = formatQuotaPercent(item.remaining_fraction, 0);
        const share = 'user_share_of_quota' in item ? item.user_share_of_quota : null;
        const label = familyLabel(item.family);
        const seg = share != null ? computeQuotaBarSegments(idle ? 0 : share, used) : null;
        const details = seg?.hasOthers
          ? `同池他人 ${formatQuotaPercent(seg.others)}，池余 ${formatQuotaPercent(item.remaining_fraction)}${fairShare ? `，${fairShare.label}` : ''}`
          : `池已用 ${formatQuotaPercent(used)}，余 ${formatQuotaPercent(item.remaining_fraction)}${fairShare ? `，${fairShare.label}` : ''}`;
        const title = !hasQuotaTrack(state) ? `${label} ${idle ? '已刷新，暂未消耗' : '按自然周'}`
          : share == null ? `${label} ${details}` : `${label} 本人占整周 ${formatQuotaPercent(share)}（${details}）`;
        return (
          <div key={item.family} title={title} className={`grid items-center gap-2 h-5 text-[11.5px] tabular-nums ${
            drawer ? 'grid-cols-[76px_minmax(0,1fr)_112px]' : 'grid-cols-[76px_minmax(0,1fr)_52px]'
          }`}>
            <span className="flex items-center gap-1 text-[var(--secondary)]">
              <FamilyDot family={item.family} /><span className="truncate">{familyLabel(item.family, true)}</span>
            </span>
            {state === 'calendar_week' ? <span className="col-span-2 text-right text-[var(--muted)]">按自然周</span> : (
              <>
                {'segments' in item ? (
                  <div className="relative py-[2px]">
                    <div className="relative h-2 rounded-full bg-[var(--segment-track)] overflow-hidden">
                      <div className="h-full flex overflow-hidden" style={{ width: `${used * 100}%`, backgroundColor: item.segments.length ? undefined : color }}>
                        {item.segments.map((s) => (
                          <span key={s.user_id ?? 'unassigned'} title={`${s.user_name} 占已用 ${formatQuotaPercent(s.share_of_used)}`}
                            style={{ width: `${s.share_of_used * 100}%`, backgroundColor: memberColorVar(s.user_color) }} />
                        ))}
                      </div>
                    </div>
                    {!idle && <FairShareTick fairShare={fairShare} />}
                  </div>
                ) : (
                  <QuotaShareBar
                    memberFraction={idle ? 0 : (share ?? 0)}
                    poolUsedFraction={used}
                    color={color}
                    fairShare={idle ? null : fairShare}
                    exhausted={exhausted}
                  />
                )}
                <span className="text-right whitespace-nowrap">
                  {share == null ? (
                    <span className={item.remaining_fraction > 0.4 && !idle ? 'text-[var(--muted)]' : remainingTone(item.remaining_fraction * 100, idle)}>
                      {idle ? '已刷新' : exhausted ? '已用完' : `剩 ${remaining}`}
                    </span>
                  ) : (
                    <>
                      <span className={share && !idle ? 'font-semibold text-[var(--fg)]' : 'text-[var(--faint)]'}>
                        {idle ? '已刷新' : share ? formatQuotaPercent(share) : '0%'}
                      </span>
                      {drawer && <span className="text-[var(--muted)]"> · 池余 {remaining}</span>}
                    </>
                  )}
                </span>
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
