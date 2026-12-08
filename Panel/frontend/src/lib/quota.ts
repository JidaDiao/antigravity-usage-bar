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

/** Maximum accepted token quota rule limit matching safe JS integer range and backend cap. */
export const MAX_QUOTA_RULE_LIMIT = 9_000_000_000_000_000;

/**
 * Parse a human-friendly token limit string (e.g. `500000`, `500K`, `50M`, `1.5B`)
 * into a positive safe integer bounded by `MAX_QUOTA_RULE_LIMIT`.
 */
export function parseTokenLimitInput(raw: string): number | null {
  const cleaned = raw.trim().replaceAll(',', '').toUpperCase();
  if (!cleaned) return null;
  const match = /^(\d+(?:\.\d+)?)\s*([KMB]?)$/.exec(cleaned);
  if (!match) return null;
  const num = Number(match[1]);
  if (!Number.isFinite(num) || num <= 0) return null;
  const unit = match[2];
  const mult = unit === 'B' ? 1_000_000_000 : unit === 'M' ? 1_000_000 : unit === 'K' ? 1_000 : 1;
  const val = Math.round(num * mult);
  if (!Number.isSafeInteger(val) || val <= 0 || val > MAX_QUOTA_RULE_LIMIT) {
    return null;
  }
  return val;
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

export interface FairShareReference {
  participantCount: number;
  fraction: number;
  pct: number;
  pctText: string;
  label: string;
}

/**
 * Compute per-capita fair-share reference (`100% / N`) for a shared pool.
 * Returns null for single-user or invalid participant counts (< 2).
 */
export function computeFairShareReference(
  participantCount: number | null | undefined
): FairShareReference | null {
  if (!participantCount || !Number.isFinite(participantCount) || participantCount < 2) {
    return null;
  }
  const count = Math.floor(participantCount);
  if (count < 2) return null;
  const fraction = 1 / count;
  const pct = fraction * 100;
  const pctText = Number.isInteger(pct) ? `${pct}%` : `${pct.toFixed(1).replace(/\.0$/, '')}%`;
  return {
    participantCount: count,
    fraction,
    pct,
    pctText,
    label: `人均 ${pctText}`,
  };
}

/**
 * Format a full-quota share ratio (e.g. `share_of_quota` / `share_of_weekly_quota`),
 * preserving `<1%` at `digits = 0` and `<0.1%` at `digits = 1` for tiny positive slices.
 */
export function formatQuotaPercent(ratio: number | null | undefined, digits = 1): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return '—';
  const pct = ratio * 100;
  if (digits === 0 && pct > 0 && pct < 1) return '<1%';
  if (digits === 1 && pct > 0 && pct < 0.1) return '<0.1%';
  return `${pct.toFixed(digits)}%`;
}
