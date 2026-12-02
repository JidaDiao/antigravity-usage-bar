import { describe, expect, it } from 'vitest';
import {
  MEMBER_COLOR_TOKENS,
  accountRoleLabel,
  detectModelFamily,
  formatCompact,
  formatCompactAxis,
  formatCountdown,
  formatCurrency,
  formatExact,
  formatMultiCurrency,
  formatPercent,
  memberColorVar,
  planTypeLabel,
  planTypeShortLabel,
  quotaWindowLabel,
} from './format';

describe('TokenFormatter parity with Usage/TokenFormatter.swift', () => {
  it('formats values below 1000 and promotes 999.6 cleanly to 1K', () => {
    expect(formatCompact(0)).toBe('0');
    expect(formatCompact(999)).toBe('999');
    expect(formatCompact(999.6)).toBe('1K');
  });

  it('formats K/M/B/T tiers with 2 decimals below 100 and 1 decimal at/above 100', () => {
    expect(formatCompact(1_250)).toBe('1.25K');
    expect(formatCompact(99_990)).toBe('99.99K');
    expect(formatCompact(125_400)).toBe('125.4K');
    expect(formatCompact(999_999)).toBe('1M');
    expect(formatCompact(2_345_678)).toBe('2.35M');
    expect(formatCompact(1_500_000_000)).toBe('1.5B');
    expect(formatCompactAxis(12_340)).toBe('12.3K');
  });

  it('formats exact numbers, percents, currencies, and detects model families', () => {
    expect(formatExact(1234567)).toBe('1,234,567');
    expect(formatPercent(0.875)).toBe('87.5%');
    expect(formatPercent(null)).toBe('—');
    expect(formatCurrency(33.33, 'USD')).toBe('$33.33');
    expect(formatCurrency(66.5, 'CNY')).toBe('¥66.50');
    expect(detectModelFamily('MODEL_GOOGLE_GEMINI_2_5_PRO')).toBe('gemini');
    expect(detectModelFamily('orchestrator_argon')).toBe('gemini');
    expect(detectModelFamily('carbon-v1')).toBe('gemini');
    expect(detectModelFamily('neon-fast')).toBe('gemini');
    expect(detectModelFamily('hydrogen-preview')).toBe('gemini');
    expect(detectModelFamily('claude-opus-4-5-thinking')).toBe('claude');
    expect(detectModelFamily('gpt-5-codex')).toBe('gpt');
    expect(detectModelFamily(null, '未知模型')).toBe('other');
  });

  it('formats quota reset countdowns and decoupled account/pool labels', () => {
    expect(formatCountdown(0)).toBe('已重置');
    expect(formatCountdown(900)).toBe('15m 后重置');
    expect(formatCountdown(7_500)).toBe('2h5m 后重置');
    expect(formatCountdown(90_000)).toBe('1天1h 后重置');
    expect(accountRoleLabel('primary')).toBe('主账号');
    expect(accountRoleLabel('family_member')).toBe('家庭子账号');
    expect(accountRoleLabel('standalone')).toBe('独立账号');
    expect(planTypeLabel('ultra_20x')).toBe('Ultra 20x');
    expect(planTypeLabel('ultra_5x')).toBe('Ultra 5x');
    expect(planTypeLabel('ultra')).toBe('Ultra');
    expect(planTypeLabel('pro')).toBe('Pro');
    expect(planTypeShortLabel('ultra_20x')).toBe('20x');
    expect(planTypeShortLabel('ultra_5x')).toBe('5x');
    expect(planTypeShortLabel('ultra')).toBe('Ultra');
    expect(formatMultiCurrency({ USD: 120, CNY: 288.5 })).toBe('¥288.50 + $120.00');
    expect(formatMultiCurrency({})).toBe('—');
    expect(MEMBER_COLOR_TOKENS).toHaveLength(16);
    expect(memberColorVar('cyan')).toBe('var(--mc-cyan)');
    expect(memberColorVar('unknown-color')).toBe('var(--mc-indigo)');
    expect(quotaWindowLabel('5h')).toBe('5h');
    expect(quotaWindowLabel('weekly')).toBe('周');
    expect(quotaWindowLabel('daily')).toBe('日');
    expect(quotaWindowLabel('model')).toBe('模型');
  });
});
