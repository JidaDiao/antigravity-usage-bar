import type { FairShareReference } from '../../lib/quota';
import { FairShareTick } from './FairShareTick';

export interface QuotaBarSegments {
  member: number;
  others: number;
  poolUsed: number;
  remaining: number;
  memberWidthPct: number;
  othersWidthPct: number;
  hasOthers: boolean;
}

/**
 * Split a full-week (0..1) quota track into three mutually exclusive visual bands:
 * `[highlighted member][other pool members][remaining weekly quota]`.
 */
export function computeQuotaBarSegments(
  memberFraction: number,
  poolUsedFraction: number | null | undefined
): QuotaBarSegments {
  const member = Math.min(Math.max(Number.isFinite(memberFraction) ? memberFraction : 0, 0), 1);
  const rawPoolUsed =
    poolUsedFraction != null && Number.isFinite(poolUsedFraction) ? poolUsedFraction : member;
  const poolUsed = Math.min(Math.max(rawPoolUsed, member), 1);
  const others = Math.max(0, poolUsed - member);
  const remaining = Math.max(0, 1 - poolUsed);

  // Preserve exact percentage when >= 0.8% while lifting tiny positive slices so they stay legible.
  const memberWidthPct = member > 0 ? Math.min(Math.max(member * 100, 0.8), 100) : 0;
  const rawPoolPct = poolUsed > 0 ? Math.min(Math.max(poolUsed * 100, memberWidthPct), 100) : 0;
  const hasOthers = others > 0.0005;
  const rawOthersWidthPct = hasOthers
    ? Math.max(0, Math.min(100 - memberWidthPct, rawPoolPct - memberWidthPct))
    : 0;
  const othersWidthPct =
    hasOthers && rawOthersWidthPct < 0.6 && memberWidthPct < 99.4
      ? Math.min(100 - memberWidthPct, 0.6)
      : rawOthersWidthPct;

  return {
    member,
    others,
    poolUsed,
    remaining,
    memberWidthPct,
    othersWidthPct,
    hasOthers,
  };
}

export interface QuotaShareBarProps {
  /** Member's share of the full weekly quota (0..1). */
  memberFraction: number;
  /** Total pool used fraction of the full weekly quota (0..1). */
  poolUsedFraction: number | null | undefined;
  /** Member color CSS value (always the member's own color, never the pool color). */
  color: string;
  /** Optional per-capita fair-share reference (`100% / N`). */
  fairShare?: FairShareReference | null;
  /** Subtle warning tint when the weekly quota bucket is exhausted. */
  exhausted?: boolean;
  /** Tooltip text explaining exact percentages. */
  title?: string;
}

/**
 * Full-week (0..100%) quota bar segmented as `[member (user color) | others (neutral gray) | remaining (track)]`
 * with an optional vertical dashed fair-share marker.
 */
export function QuotaShareBar({
  memberFraction,
  poolUsedFraction,
  color,
  fairShare = null,
  exhausted = false,
  title,
}: QuotaShareBarProps) {
  const seg = computeQuotaBarSegments(memberFraction, poolUsedFraction);
  const hasMember = seg.memberWidthPct > 0;
  const showOthers = seg.hasOthers && seg.othersWidthPct > 0;

  return (
    <div className="relative py-[2px]" title={title}>
      <div
        className={`h-2 w-full rounded-full overflow-hidden flex ${
          exhausted ? 'bg-[var(--red-soft)]' : 'bg-[var(--segment-track)]'
        }`}
      >
        {hasMember && (
          <div
            className={`h-full shrink-0 fill-transition ${showOthers ? 'rounded-l-full' : 'rounded-full'}`}
            style={{ width: `${seg.memberWidthPct}%`, backgroundColor: color }}
          />
        )}
        {showOthers && (
          <div
            className={`h-full shrink-0 fill-transition ${
              hasMember ? 'rounded-r-full border-l border-[var(--card)]/90' : 'rounded-full'
            } ${exhausted ? 'bg-[var(--red)]/25' : 'bg-[var(--quota-others)]'}`}
            style={{ width: `${seg.othersWidthPct}%` }}
          />
        )}
      </div>
      <FairShareTick fairShare={fairShare} />
    </div>
  );
}

export interface QuotaBarLegendProps {
  /** Label for the colored member segment, e.g. `彩色 = 本人占整周`. */
  memberLabel?: string;
  /** Specific dot color for a single-member context; omit to show a neutral accent swatch for multi-member lists. */
  memberColor?: string;
  /** Show the neutral gray `同池他人` swatch (only when at least one bar displays others). */
  showOthers?: boolean;
  /** Label for the neutral gray segment. */
  othersLabel?: string;
  /** Optional fair-share reference; displays dashed tick legend when present. */
  fairShare?: FairShareReference | null;
  /** Show fair-share legend text even when multiple pools have different participant counts. */
  genericFairShareLabel?: string;
}

/**
 * Compact inline legend pairing visual bar cues (color swatch, neutral gray others swatch,
 * dashed fair-share tick) directly with their meaning.
 */
export function QuotaBarLegend({
  memberLabel = '彩色 = 本人占整周',
  memberColor,
  showOthers = false,
  othersLabel = '同池他人',
  fairShare = null,
  genericFairShareLabel,
}: QuotaBarLegendProps) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--faint)] tabular-nums">
      <span className="inline-flex items-center gap-1.5">
        {memberColor ? (
          <span
            aria-hidden="true"
            className="w-2 h-2 rounded-full shrink-0"
            style={{ backgroundColor: memberColor }}
          />
        ) : (
          <span
            aria-hidden="true"
            className="w-2.5 h-1.5 rounded-full shrink-0"
            style={{
              background: 'linear-gradient(90deg, var(--mc-emerald) 0%, var(--mc-indigo) 50%, var(--mc-coral) 100%)',
            }}
          />
        )}
        <span>{memberLabel}</span>
      </span>
      {showOthers && (
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className="w-2 h-2 rounded-full shrink-0 bg-[var(--quota-others)]" />
          <span>{othersLabel}</span>
        </span>
      )}
      {fairShare ? (
        <span
          className="inline-flex items-center gap-1.5"
          title={`${fairShare.participantCount} 人同拼 · 单人人均周额度参考 ${fairShare.pctText}`}
        >
          <svg
            aria-hidden="true"
            width="2"
            height="10"
            viewBox="0 0 2 10"
            className="shrink-0 text-[var(--secondary)]/65"
          >
            <line x1="1" y1="0" x2="1" y2="10" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2.5 2" />
          </svg>
          <span>虚线为人均参考 {fairShare.pctText}</span>
        </span>
      ) : genericFairShareLabel ? (
        <span className="inline-flex items-center gap-1.5">
          <svg
            aria-hidden="true"
            width="2"
            height="10"
            viewBox="0 0 2 10"
            className="shrink-0 text-[var(--secondary)]/65"
          >
            <line x1="1" y1="0" x2="1" y2="10" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2.5 2" />
          </svg>
          <span>{genericFairShareLabel}</span>
        </span>
      ) : null}
    </span>
  );
}
