import { describe, expect, it } from 'vitest';
import type { LiveQuotaSnapshot } from '../types/api';
import { groupLiveQuotaBuckets } from './LiveQuotaPanel';

describe('groupLiveQuotaBuckets', () => {
  it('groups canonical quota_summary buckets by model family with weekly before 5h and live countdown', () => {
    const nowMs = Date.parse('2026-12-01T10:00:00Z');
    const snapshot: LiveQuotaSnapshot = {
      observed_at: '2026-12-01T09:57:00Z',
      age_seconds: 180,
      observed_from_account_id: 1,
      observed_from_email: 'owner@example.com',
      observed_from_device_id: 'dev-1',
      source: 'quota_summary',
      has_weekly_bucket: true,
      mismatch_warning: false,
      buckets: [
        {
          bucket_id: 'claude_gpt:5h',
          label: 'Claude and GPT models',
          window: '5h',
          remaining_fraction: 1.0,
          reset_time: null,
          is_expired: false,
          reset_in_seconds: null,
        },
        {
          bucket_id: 'claude_gpt:weekly',
          label: 'Claude and GPT models',
          window: 'weekly',
          remaining_fraction: 0.64,
          reset_time: '2026-12-05T20:00:00Z',
          is_expired: false,
          reset_in_seconds: 999,
        },
        {
          bucket_id: 'gemini:5h',
          label: 'Gemini Models',
          window: '5h',
          remaining_fraction: 0.98,
          reset_time: '2026-12-01T14:33:00Z',
          is_expired: false,
          reset_in_seconds: 999,
        },
        {
          bucket_id: 'gemini:weekly',
          label: 'Gemini Models',
          window: 'weekly',
          remaining_fraction: 0.67,
          reset_time: '2026-12-05T08:00:00Z',
          is_expired: false,
          reset_in_seconds: 999,
        },
      ],
    };

    const result = groupLiveQuotaBuckets(snapshot, nowMs);
    expect(result.hasWeekly).toBe(true);
    expect(result.consolidatedLegacy).toBe(false);
    expect(result.groups.map((g) => g.groupLabel)).toEqual([
      'Gemini Models',
      'Claude and GPT models',
    ]);

    expect(result.groups[0].buckets.map((b) => [b.window, b.remainingFraction])).toEqual([
      ['weekly', 0.67],
      ['5h', 0.98],
    ]);
    // Live countdown recomputed from reset_time - nowMs instead of stale server value
    expect(result.groups[0].buckets[1].resetInSeconds).toBe(4 * 3600 + 33 * 60);
    expect(result.groups[0].buckets[1].isExpired).toBe(false);

    expect(result.groups[1].buckets.map((b) => [b.window, b.remainingFraction])).toEqual([
      ['weekly', 0.64],
      ['5h', 1.0],
    ]);
    expect(result.groups[1].buckets[1].resetInSeconds).toBeNull();
  });

  it('consolidates legacy 7-row 5h snapshots (Orchestrator + Flash/Pro + Claude/GPT) into 2 families and marks expired buckets', () => {
    const nowMs = Date.parse('2026-12-01T15:00:00Z');
    const snapshot: LiveQuotaSnapshot = {
      observed_at: '2026-12-01T09:57:00Z',
      age_seconds: 180,
      observed_from_account_id: 2,
      observed_from_email: 'legacy@example.com',
      observed_from_device_id: 'dev-legacy',
      source: null,
      has_weekly_bucket: false,
      mismatch_warning: false,
      buckets: [
        {
          bucket_id: 'claude',
          label: 'Claude',
          window: '5h',
          remaining_fraction: 1.0,
          reset_time: '2026-12-01T15:30:00Z',
          is_expired: false,
          reset_in_seconds: 5000,
        },
        {
          bucket_id: 'gpt',
          label: 'GPT',
          window: '5h',
          remaining_fraction: 0.92,
          reset_time: '2026-12-01T15:20:00Z',
          is_expired: false,
          reset_in_seconds: 5000,
        },
        {
          bucket_id: 'gemini_flash',
          label: 'Gemini Flash',
          window: '5h',
          remaining_fraction: 0.99,
          reset_time: '2026-12-01T14:35:00Z',
          is_expired: false,
          reset_in_seconds: 5000,
        },
        {
          bucket_id: 'gemini_pro',
          label: 'Gemini Pro',
          window: '5h',
          remaining_fraction: 0.95,
          reset_time: '2026-12-01T14:35:00Z',
          is_expired: false,
          reset_in_seconds: 5000,
        },
        {
          bucket_id: 'orch_argon',
          label: 'Orchestrator (Argon)',
          window: '5h',
          remaining_fraction: 0.99,
          reset_time: '2026-12-01T14:35:00Z',
          is_expired: false,
          reset_in_seconds: 5000,
        },
        {
          bucket_id: 'orch_carbon',
          label: 'Orchestrator (Carbon)',
          window: '5h',
          remaining_fraction: 0.99,
          reset_time: '2026-12-01T14:35:00Z',
          is_expired: false,
          reset_in_seconds: 5000,
        },
        {
          bucket_id: 'orch_neon',
          label: 'Orchestrator (Neon)',
          window: '5h',
          remaining_fraction: 0.99,
          reset_time: '2026-12-01T14:35:00Z',
          is_expired: false,
          reset_in_seconds: 5000,
        },
      ],
    };

    const result = groupLiveQuotaBuckets(snapshot, nowMs);
    expect(result.hasWeekly).toBe(false);
    expect(result.consolidatedLegacy).toBe(true);
    expect(result.groups.map((g) => g.groupLabel)).toEqual([
      'Gemini Models',
      'Claude and GPT models',
    ]);

    // All Gemini sub-buckets are expired -> normalized to reset (remainingFraction = 1.0, isExpired = true, resetInSeconds = 0)
    expect(result.groups[0].buckets).toHaveLength(1);
    expect(result.groups[0].buckets[0].remainingFraction).toBe(1.0);
    expect(result.groups[0].buckets[0].isExpired).toBe(true);
    expect(result.groups[0].buckets[0].resetInSeconds).toBe(0);

    expect(result.groups[1].buckets).toHaveLength(1);
    expect(result.groups[1].buckets[0].remainingFraction).toBe(0.92);
    expect(result.groups[1].buckets[0].isExpired).toBe(false);
    expect(result.groups[1].buckets[0].resetInSeconds).toBe(20 * 60);
  });

  it('prefers active sub-bucket over expired sub-bucket when consolidating legacy snapshots in either order', () => {
    const nowMs = Date.parse('2026-12-01T15:00:00Z');
    const expiredFlash = {
      bucket_id: 'gemini_flash',
      label: 'Gemini Flash',
      window: '5h',
      remaining_fraction: 0.1,
      reset_time: '2026-12-01T14:00:00Z',
      is_expired: true,
      reset_in_seconds: 0,
    };
    const activePro = {
      bucket_id: 'gemini_pro',
      label: 'Gemini Pro',
      window: '5h',
      remaining_fraction: 0.4,
      reset_time: '2026-12-01T17:30:00Z',
      is_expired: false,
      reset_in_seconds: 9000,
    };

    for (const buckets of [
      [expiredFlash, activePro],
      [activePro, expiredFlash],
    ]) {
      const snapshot: LiveQuotaSnapshot = {
        observed_at: '2026-12-01T14:55:00Z',
        age_seconds: 300,
        observed_from_account_id: null,
        observed_from_email: null,
        observed_from_device_id: null,
        source: null,
        has_weekly_bucket: false,
        mismatch_warning: false,
        buckets,
      };
      const result = groupLiveQuotaBuckets(snapshot, nowMs);
      expect(result.consolidatedLegacy).toBe(true);
      expect(result.groups).toHaveLength(1);
      expect(result.groups[0].groupLabel).toBe('Gemini Models');
      expect(result.groups[0].buckets).toHaveLength(1);
      expect(result.groups[0].buckets[0].isExpired).toBe(false);
      expect(result.groups[0].buckets[0].remainingFraction).toBe(0.4);
      expect(result.groups[0].buckets[0].resetTime).toBe('2026-12-01T17:30:00Z');
      expect(result.groups[0].buckets[0].resetInSeconds).toBe(2.5 * 3600);
    }
  });
});
