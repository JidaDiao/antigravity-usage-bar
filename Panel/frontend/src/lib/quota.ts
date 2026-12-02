/** Pure helpers for reading shared quota "charge" and projecting burn until reset. */

export interface BurnProjection {
  /** Used fraction expected at reset if the current pace continues (may exceed 1). */
  projectedUsedFraction: number | null;
  /** Seconds from now until the quota runs out at the current pace. */
  exhaustInSeconds: number | null;
  /** True when, at the current pace, the quota empties before the window resets. */
  exhaustsBeforeReset: boolean;
}

const EMPTY: BurnProjection = { projectedUsedFraction: null, exhaustInSeconds: null, exhaustsBeforeReset: false };

// Under ~2h of cycle data the pace is mostly noise, so we don't project.
const MIN_ELAPSED_MS = 2 * 3600 * 1000;

/**
 * Linear pace projection for a quota window: `used / elapsed` extrapolated to the reset time.
 * Returns empty projections when there isn't enough signal to be honest about it.
 */
export function projectBurn(
  usedFraction: number,
  cycleStartIso: string | null | undefined,
  resetIso: string | null | undefined,
  nowMs: number
): BurnProjection {
  if (!cycleStartIso || !resetIso || !(usedFraction > 0)) return EMPTY;
  const startMs = Date.parse(cycleStartIso);
  const resetMs = Date.parse(resetIso);
  if (Number.isNaN(startMs) || Number.isNaN(resetMs) || resetMs <= nowMs) return EMPTY;
  const elapsed = nowMs - startMs;
  const total = resetMs - startMs;
  if (elapsed < MIN_ELAPSED_MS || total <= 0) return EMPTY;

  const used = Math.min(1, usedFraction);
  const projectedUsedFraction = used * (total / elapsed);
  if (used >= 1) {
    return { projectedUsedFraction, exhaustInSeconds: 0, exhaustsBeforeReset: true };
  }
  const exhaustInMs = ((1 - used) / used) * elapsed;
  return {
    projectedUsedFraction,
    exhaustInSeconds: Math.round(exhaustInMs / 1000),
    exhaustsBeforeReset: exhaustInMs < resetMs - nowMs,
  };
}

/** Compact family label for quota buckets reported by the clients. */
export function shortFamilyLabel(label: string): string {
  const low = label.toLowerCase();
  if (low.startsWith('gemini')) return 'Gemini';
  if (low.includes('claude') || low.includes('gpt')) return 'Claude / GPT';
  return label;
}

/** Human duration without the "后重置" suffix, e.g. `3天5小时`, `2小时10分`, `25分钟`. */
export function formatDurationZh(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds <= 0) return '';
  const totalMins = Math.ceil(seconds / 60);
  if (totalMins < 60) return `${totalMins}分钟`;
  const hours = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  if (hours < 24) return mins > 0 ? `${hours}小时${mins}分` : `${hours}小时`;
  const days = Math.floor(hours / 24);
  const remHours = hours % 24;
  return remHours > 0 ? `${days}天${remHours}小时` : `${days}天`;
}
