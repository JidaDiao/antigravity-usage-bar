import type { FairShareReference } from '../../lib/quota';

/**
 * Vertical dashed fair-share reference marker (`100% / N`) placed as a sibling
 * inside a `relative py-[2px]` meter wrapper so it extends cleanly past the bar
 * without getting clipped by `overflow-hidden`.
 */
export function FairShareTick({ fairShare }: { fairShare: FairShareReference | null }) {
  if (!fairShare) return null;
  return (
    <span
      aria-hidden="true"
      title={`${fairShare.participantCount} 人同拼 · 单人人均周额度参考 ${fairShare.pctText}`}
      className="pointer-events-none absolute top-0 bottom-0 z-10 border-l-[1.5px] border-dashed border-[var(--secondary)]/65"
      style={{ left: `${fairShare.pct}%` }}
    />
  );
}

/** Compact inline legend explaining the dashed fair-share reference tick. */
export function FairShareLegendBadge({ fairShare }: { fairShare: FairShareReference | null }) {
  if (!fairShare) return null;
  return (
    <span
      className="inline-flex items-center gap-1.5 text-[11px] text-[var(--faint)] tabular-nums"
      title={`${fairShare.participantCount} 人同拼 · 单人人均周额度参考 ${fairShare.pctText}`}
    >
      <span
        aria-hidden="true"
        className="inline-block h-3 border-l-[1.5px] border-dashed border-[var(--secondary)]/65"
      />
      <span>虚线为人均参考 {fairShare.pctText}</span>
    </span>
  );
}
