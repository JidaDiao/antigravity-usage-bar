import type { CostCurrency } from '../types/api';

interface Tier {
  divisor: number;
  suffix: string;
}

const TIERS: Tier[] = [
  { divisor: 1_000, suffix: 'K' },
  { divisor: 1_000_000, suffix: 'M' },
  { divisor: 1_000_000_000, suffix: 'B' },
  { divisor: 1_000_000_000_000, suffix: 'T' },
];

const EXACT_INT = new Intl.NumberFormat('en-US', {
  maximumFractionDigits: 0,
  useGrouping: true,
});

const TIER_FORMATTERS = new Map<string, Intl.NumberFormat>();

function getTierFormatter(useGrouping: boolean, fractionDigits: number): Intl.NumberFormat {
  const key = `${useGrouping ? '1' : '0'}:${fractionDigits}`;
  let formatter = TIER_FORMATTERS.get(key);
  if (!formatter) {
    formatter = new Intl.NumberFormat('en-US', {
      useGrouping,
      minimumFractionDigits: 0,
      maximumFractionDigits: fractionDigits,
    });
    TIER_FORMATTERS.set(key, formatter);
  }
  return formatter;
}

function roundHalfUp(value: number, scale: number): number {
  const factor = 10 ** scale;
  return Math.floor(value * factor + 0.5 + 1e-12) / factor;
}

function formatTiered(magnitude: number, sign: string, fixedScale: number | null): string {
  let tierIndex = 0;
  while (tierIndex + 1 < TIERS.length && magnitude >= TIERS[tierIndex + 1].divisor) {
    tierIndex += 1;
  }

  while (true) {
    const tier = TIERS[tierIndex];
    const scaled = magnitude / tier.divisor;
    const fractionDigits = fixedScale ?? (scaled < 100 ? 2 : 1);
    const rounded = roundHalfUp(scaled, fractionDigits);

    if (rounded >= 1_000 && tierIndex + 1 < TIERS.length) {
      tierIndex += 1;
      continue;
    }

    const formatted = getTierFormatter(rounded >= 1_000, fractionDigits).format(rounded);
    return `${sign}${formatted}${tier.suffix}`;
  }
}

function formatCompactInternal(value: number, fixedScale: number | null): string {
  if (!Number.isFinite(value)) return '0';
  const negative = value < 0;
  const magnitude = Math.abs(value);
  const sign = negative ? '-' : '';

  if (magnitude < 1_000) {
    const roundedInt = roundHalfUp(magnitude, 0);
    if (roundedInt < 1_000) {
      return `${sign}${Math.trunc(roundedInt)}`;
    }
    return formatTiered(roundedInt, sign, fixedScale);
  }
  return formatTiered(magnitude, sign, fixedScale);
}

/** Matches Usage/TokenFormatter.swift compact formatting rules. */
export function formatCompact(value: number): string {
  return formatCompactInternal(value, null);
}

/** Matches Usage/TokenFormatter.swift compactAxis formatting rules. */
export function formatCompactAxis(value: number): string {
  return formatCompactInternal(value, 1);
}

export function formatExact(value: number): string {
  if (!Number.isFinite(value)) return '0';
  return EXACT_INT.format(Math.round(value));
}

export function formatTokens(value: number, compact: boolean): string {
  return compact ? formatCompact(value) : formatExact(value);
}

export function formatPercent(ratio: number | null | undefined, digits = 1): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return '—';
  const pct = ratio * 100;
  if (pct > 0 && pct < 0.1) return '<0.1%';
  return `${pct.toFixed(digits)}%`;
}

export function formatCurrency(amount: number | null | undefined, currency: CostCurrency | string): string {
  if (amount === null || amount === undefined || !Number.isFinite(amount)) return '—';
  const symbol = currency === 'CNY' ? '¥' : '$';
  return `${symbol}${amount.toFixed(2)}`;
}

export function formatMultiCurrency(amountsByCurrency: Record<string, number> | null | undefined): string {
  if (!amountsByCurrency) return '—';
  const entries = Object.entries(amountsByCurrency)
    .filter(([, val]) => Number.isFinite(val) && val > 0)
    .sort(([a], [b]) => a.localeCompare(b));
  if (entries.length === 0) return '—';
  return entries.map(([curr, amt]) => formatCurrency(amt, curr)).join(' + ');
}

export function relativeTime(isoString: string | null | undefined, nowMs: number = Date.now()): string {
  if (!isoString) return '从未上报';
  const ts = Date.parse(isoString);
  if (Number.isNaN(ts)) return '—';
  const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  if (diffSec < 15) return '刚刚';
  if (diffSec < 60) return `${diffSec} 秒前`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86_400) return `${Math.floor(diffSec / 3600)} 小时前`;
  return `${Math.floor(diffSec / 86_400)} 天前`;
}

export type ModelFamily = 'gemini' | 'claude' | 'gpt' | 'other';

/** Matches Usage/ModelDisplayName.swift family classification. */
export function detectModelFamily(modelId: string | null | undefined, displayName?: string): ModelFamily {
  const probe = `${modelId ?? ''} ${displayName ?? ''}`.toLowerCase();
  if (
    probe.includes('gemini') ||
    probe.includes('argon') ||
    probe.includes('carbon') ||
    probe.includes('neon') ||
    probe.includes('hydrogen') ||
    probe.includes('orchestrator')
  ) {
    return 'gemini';
  }
  if (probe.includes('claude')) return 'claude';
  if (
    probe.includes('gpt') ||
    probe.includes('codex') ||
    /\bo[134]\b/.test(probe) ||
    probe.startsWith('o1') ||
    probe.startsWith('o3') ||
    probe.startsWith('o4')
  ) {
    return 'gpt';
  }
  return 'other';
}

export function familyColorVar(family: ModelFamily): string {
  switch (family) {
    case 'gemini':
      return 'var(--fam-gemini)';
    case 'claude':
      return 'var(--fam-claude)';
    case 'gpt':
      return 'var(--fam-gpt)';
    default:
      return 'var(--fam-other)';
  }
}

export const MEMBER_COLOR_TOKENS = [
  'indigo',
  'sky',
  'emerald',
  'coral',
  'amber',
  'violet',
  'rose',
  'teal',
  'blue',
  'orange',
  'cyan',
  'lime',
  'fuchsia',
  'slate',
  'pink',
  'yellow',
] as const;

export function memberColorVar(token: string | null | undefined): string {
  if (token && (MEMBER_COLOR_TOKENS as readonly string[]).includes(token)) {
    return `var(--mc-${token})`;
  }
  return 'var(--mc-indigo)';
}

export function memberInitial(name: string): string {
  const trimmed = name.trim();
  if (!trimmed) return '?';
  return Array.from(trimmed)[0].toUpperCase();
}

export function formatCountdown(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '';
  if (seconds <= 0) return '已重置';
  const totalMins = Math.ceil(seconds / 60);
  if (totalMins < 60) return `${totalMins}m 后重置`;
  const hours = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  if (hours < 24) return mins > 0 ? `${hours}h${mins}m 后重置` : `${hours}h 后重置`;
  const days = Math.floor(hours / 24);
  const remHours = hours % 24;
  return remHours > 0 ? `${days}天${remHours}h 后重置` : `${days}天 后重置`;
}

export function accountRoleLabel(role: string | null | undefined): string {
  switch (role) {
    case 'primary':
      return '主账号';
    case 'family_member':
      return '家庭子账号';
    case 'standalone':
      return '独立账号';
    default:
      return '待标注';
  }
}

export function planTypeLabel(planType: string | null | undefined): string {
  switch (planType) {
    case 'ultra_20x':
      return 'Ultra 20x';
    case 'ultra_5x':
      return 'Ultra 5x';
    case 'ultra':
      return 'Ultra';
    case 'pro':
      return 'Pro';
    case 'free':
      return 'Free';
    case 'custom':
      return '自定义';
    default:
      return '订阅池';
  }
}

export function planTypeShortLabel(planType: string | null | undefined): string {
  switch (planType) {
    case 'ultra_20x':
      return '20x';
    case 'ultra_5x':
      return '5x';
    case 'ultra':
      return 'Ultra';
    case 'pro':
      return 'Pro';
    case 'free':
      return 'Free';
    case 'custom':
      return '自定义';
    default:
      return '订阅';
  }
}

export function quotaWindowLabel(window: string | null | undefined): string {
  switch (window) {
    case '5h':
      return '5h';
    case 'weekly':
      return '周';
    case 'daily':
      return '日';
    case 'model':
      return '模型';
    default:
      return window || '窗口';
  }
}
