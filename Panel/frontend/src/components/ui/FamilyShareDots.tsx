import { familyColorVar, familyLabel, sortFamilies } from '../../lib/cycle';
import { formatQuotaPercent } from '../../lib/quota';
import type { UserPoolWeeklyFamilyItem, WeeklyQuotaParticipant } from '../../types/api';

export function FamilyDot({ family }: { family: string }) {
  return <span aria-hidden="true" className="w-1.5 h-1.5 rounded-full shrink-0" style={{ backgroundColor: familyColorVar(family) }} />;
}

export function FamilyShareDots({ source, separator = true }: {
  source: WeeklyQuotaParticipant['by_family'] | UserPoolWeeklyFamilyItem[];
  separator?: boolean;
}) {
  const shares = Array.isArray(source)
    ? source.filter((f) => f.cycle_state !== 'calendar_week' && f.cycle_state !== 'reset_idle')
      .map((f) => ({ family: f.family, tokens: f.user_tokens, share: f.user_share_of_quota }))
    : Object.entries(source ?? {}).map(([family, f]) => ({ family, tokens: f.tokens, share: f.share_of_quota }));
  const visible = sortFamilies(shares.filter((f) => f.tokens > 0 && f.share != null));
  if (!visible.length) return null;
  const label = visible.map((f) => `${familyLabel(f.family)} 占整周 ${formatQuotaPercent(f.share, 0)}`).join('，');
  return (
    <span role="img" aria-label={label} title={label} className="inline-flex items-center gap-1.5 tabular-nums whitespace-nowrap">
      {separator && '·'}
      {visible.slice(0, 2).map((f) => (
        <span key={f.family} className="inline-flex items-center gap-1">
          <FamilyDot family={f.family} />{formatQuotaPercent(f.share, 0)}
        </span>
      ))}
      {visible.length > 2 && `+${visible.length - 2}`}
    </span>
  );
}
