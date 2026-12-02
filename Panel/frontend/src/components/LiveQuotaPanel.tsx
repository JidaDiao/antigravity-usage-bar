import { Clock, ShieldAlert } from 'lucide-react';
import type { LiveQuotaBucket, LiveQuotaSnapshot } from '../types/api';
import { formatCountdown, quotaWindowLabel, relativeTime } from '../lib/format';

export interface DisplayQuotaBucket {
  bucketId: string;
  label: string;
  window: string;
  remainingFraction: number;
  resetTime: string | null;
  isExpired: boolean;
  resetInSeconds: number | null;
}

export interface DisplayQuotaGroup {
  groupLabel: string;
  buckets: DisplayQuotaBucket[];
}

const GROUP_DISPLAY_ORDER: Record<string, number> = {
  'Gemini Models': 0,
  'Claude and GPT models': 1,
};

const WINDOW_DISPLAY_ORDER: Record<string, number> = {
  weekly: 0,
  '5h': 1,
  daily: 2,
  model: 3,
  unknown: 4,
};

function canonicalLegacyLabel(rawLabel: string): string {
  const low = rawLabel.toLowerCase();
  if (
    low.includes('gemini') ||
    low.includes('argon') ||
    low.includes('carbon') ||
    low.includes('neon') ||
    low.includes('hydrogen') ||
    low.includes('orchestrator')
  ) {
    return 'Gemini Models';
  }
  if (low.includes('claude') || low.includes('gpt') || low.includes('codex') || low.includes('openai')) {
    return 'Claude and GPT models';
  }
  return rawLabel;
}

function shouldConsolidateLegacyBuckets(snapshot: LiveQuotaSnapshot): boolean {
  if (snapshot.source === 'quota_summary' || snapshot.has_weekly_bucket) {
    return false;
  }
  const hasOrchestrator = snapshot.buckets.some((b) => b.label.toLowerCase().includes('orchestrator'));
  const hasSplitGemini =
    snapshot.buckets.some((b) => b.label.toLowerCase() === 'gemini flash') &&
    snapshot.buckets.some((b) => b.label.toLowerCase() === 'gemini pro');
  const hasSplitThirdParty =
    snapshot.buckets.some((b) => b.label.toLowerCase() === 'claude') &&
    snapshot.buckets.some((b) => b.label.toLowerCase() === 'gpt');
  return hasOrchestrator || hasSplitGemini || hasSplitThirdParty;
}

function computeLiveTiming(
  bucket: LiveQuotaBucket,
  nowMs: number
): { isExpired: boolean; resetInSeconds: number | null } {
  if (bucket.reset_time) {
    const resetMs = Date.parse(bucket.reset_time);
    if (!Number.isNaN(resetMs)) {
      if (resetMs <= nowMs) {
        return { isExpired: true, resetInSeconds: 0 };
      }
      return {
        isExpired: false,
        resetInSeconds: Math.max(0, Math.floor((resetMs - nowMs) / 1000)),
      };
    }
  }
  return {
    isExpired: bucket.is_expired,
    resetInSeconds: bucket.reset_in_seconds,
  };
}

export function groupLiveQuotaBuckets(
  snapshot: LiveQuotaSnapshot,
  nowMs: number
): { groups: DisplayQuotaGroup[]; hasWeekly: boolean; consolidatedLegacy: boolean } {
  const consolidate = shouldConsolidateLegacyBuckets(snapshot);
  const byGroupAndWindow = new Map<string, DisplayQuotaBucket>();

  for (const raw of snapshot.buckets) {
    const groupLabel = consolidate ? canonicalLegacyLabel(raw.label) : raw.label;
    const timing = computeLiveTiming(raw, nowMs);
    const effectiveFrac = timing.isExpired ? 1.0 : raw.remaining_fraction;
    const key = `${groupLabel}|${raw.window}`;
    const existing = byGroupAndWindow.get(key);
    if (!existing) {
      byGroupAndWindow.set(key, {
        bucketId: raw.bucket_id,
        label: groupLabel,
        window: raw.window,
        remainingFraction: effectiveFrac,
        resetTime: raw.reset_time,
        isExpired: timing.isExpired,
        resetInSeconds: timing.resetInSeconds,
      });
    } else {
      const existingEffectiveFrac = existing.isExpired ? 1.0 : existing.remainingFraction;
      if (existing.isExpired && !timing.isExpired) {
        // Active incoming bucket always takes precedence over an expired sub-bucket.
        byGroupAndWindow.set(key, {
          ...existing,
          remainingFraction: effectiveFrac,
          resetTime: raw.reset_time,
          isExpired: false,
          resetInSeconds: timing.resetInSeconds,
        });
      } else if (!existing.isExpired && timing.isExpired) {
        // Active existing bucket stays active and ignores expired sub-bucket.
        byGroupAndWindow.set(key, {
          ...existing,
          remainingFraction: existingEffectiveFrac,
        });
      } else if (!existing.isExpired && !timing.isExpired) {
        // Both active: keep min remainingFraction and earlier resetTime.
        const nextFrac = Math.min(existingEffectiveFrac, effectiveFrac);
        let nextResetTime = existing.resetTime;
        let nextResetSec = existing.resetInSeconds;
        if (raw.reset_time) {
          const rawMs = Date.parse(raw.reset_time);
          const existingMs = existing.resetTime ? Date.parse(existing.resetTime) : Number.NaN;
          if (!existing.resetTime || Number.isNaN(existingMs) || (!Number.isNaN(rawMs) && rawMs < existingMs)) {
            nextResetTime = raw.reset_time;
            nextResetSec = timing.resetInSeconds;
          }
        }
        byGroupAndWindow.set(key, {
          ...existing,
          remainingFraction: nextFrac,
          resetTime: nextResetTime,
          isExpired: false,
          resetInSeconds: nextResetSec,
        });
      } else {
        // Both expired: normalized to reset (100% remaining, 0s).
        byGroupAndWindow.set(key, {
          ...existing,
          remainingFraction: 1.0,
          isExpired: true,
          resetInSeconds: 0,
        });
      }
    }
  }

  const groupMap = new Map<string, DisplayQuotaBucket[]>();
  for (const item of byGroupAndWindow.values()) {
    const arr = groupMap.get(item.label) ?? [];
    arr.push(item);
    groupMap.set(item.label, arr);
  }

  const groups: DisplayQuotaGroup[] = Array.from(groupMap.entries())
    .map(([groupLabel, buckets]) => ({
      groupLabel,
      buckets: buckets.sort(
        (a, b) =>
          (WINDOW_DISPLAY_ORDER[a.window] ?? 9) - (WINDOW_DISPLAY_ORDER[b.window] ?? 9) ||
          a.bucketId.localeCompare(b.bucketId)
      ),
    }))
    .sort(
      (a, b) =>
        (GROUP_DISPLAY_ORDER[a.groupLabel] ?? 9) - (GROUP_DISPLAY_ORDER[b.groupLabel] ?? 9) ||
        a.groupLabel.localeCompare(b.groupLabel)
    );

  const hasWeekly =
    Boolean(snapshot.has_weekly_bucket) ||
    groups.some((g) => g.buckets.some((b) => b.window === 'weekly'));

  return { groups, hasWeekly, consolidatedLegacy: consolidate };
}

function windowLongLabel(window: string): string {
  switch (window) {
    case 'weekly':
      return '周额度 (Weekly)';
    case '5h':
      return '5h 滚动额度';
    case 'daily':
      return '日额度 (24h)';
    default:
      return quotaWindowLabel(window);
  }
}

export function LiveQuotaCard({
  snapshot,
  nowMs,
  title = '本机实时余量快照',
  showSourceEmail = true,
}: {
  snapshot: LiveQuotaSnapshot;
  nowMs: number;
  title?: string;
  showSourceEmail?: boolean;
}) {
  const { groups } = groupLiveQuotaBuckets(snapshot, nowMs);

  return (
    <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/50 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-[12.5px] font-semibold text-[var(--secondary)] flex items-center gap-1.5">
          <Clock className="w-3.5 h-3.5 text-[var(--accent)]" />
          {title}
        </h4>
        <span className="text-[11px] text-[var(--faint)] tabular-nums">
          {showSourceEmail && snapshot.observed_from_email ? `来自 ${snapshot.observed_from_email} · ` : ''}
          {relativeTime(snapshot.observed_at, nowMs)}
        </span>
      </div>

      {snapshot.mismatch_warning && (
        <div className="flex items-center gap-1.5 text-[11.5px] text-[var(--amber)] bg-[var(--amber-soft)] rounded-lg px-3 py-2">
          <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
          池内账号剩余比例差异较大，请核对归池设置
        </div>
      )}

      <div className="space-y-3">
        {groups.map((group) => (
          <div key={group.groupLabel} className="space-y-2">
            <div className="text-[12px] font-semibold text-[var(--fg)]">{group.groupLabel}</div>
            <div className="space-y-2 pl-2.5 border-l-2 border-[var(--separator)]">
              {group.buckets.map((b, idx) => {
                const pct = Math.round(b.remainingFraction * 100);
                const barColor = b.isExpired
                  ? 'var(--faint)'
                  : pct <= 20
                  ? 'var(--red)'
                  : pct <= 50
                  ? 'var(--amber)'
                  : 'var(--green)';
                return (
                  <div key={`${b.bucketId}-${b.window}-${idx}`} className="space-y-1 text-[12px]">
                    <div className="flex items-center justify-between gap-2 tabular-nums">
                      <span className="text-[11.5px] text-[var(--secondary)]">
                        {windowLongLabel(b.window)}
                      </span>
                      <span className="text-[11.5px] font-medium text-[var(--fg)]">
                        {b.isExpired ? (
                          <span className="text-[var(--faint)] font-normal">窗口已重置（待下次上报）</span>
                        ) : (
                          <>
                            <span>剩余 {pct}%</span>
                            {b.resetInSeconds !== null && b.resetInSeconds > 0 && (
                              <span className="text-[var(--faint)] font-normal">
                                {' '}
                                · {formatCountdown(b.resetInSeconds)}
                              </span>
                            )}
                          </>
                        )}
                      </span>
                    </div>
                    <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                      <div
                        className="h-full rounded-full transition-all duration-300"
                        style={{ width: `${b.isExpired ? 100 : pct}%`, backgroundColor: barColor }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function LiveQuotaCompactBadges({
  snapshot,
  nowMs,
  weeklyPreferred = true,
}: {
  snapshot: LiveQuotaSnapshot | null;
  nowMs: number;
  weeklyPreferred?: boolean;
}) {
  if (!snapshot || snapshot.buckets.length === 0) {
    return (
      <span className="text-[11px] text-[var(--faint)]">
        未观测到本机实时余量（纯日志统计）
      </span>
    );
  }

  const { groups, hasWeekly } = groupLiveQuotaBuckets(snapshot, nowMs);
  const displayGroups =
    weeklyPreferred && hasWeekly
      ? groups
          .map((g) => ({
            ...g,
            buckets: g.buckets.filter((b) => b.window === 'weekly'),
          }))
          .filter((g) => g.buckets.length > 0)
      : groups;

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {displayGroups.flatMap((group) =>
        group.buckets.map((b, idx) => {
          const remPct = Math.round(b.remainingFraction * 100);
          const usedPct = b.isExpired ? 0 : Math.max(0, 100 - remPct);
          const low = !b.isExpired && remPct <= 20;
          const mid = !b.isExpired && remPct > 20 && remPct <= 50;
          const tone = b.isExpired
            ? 'bg-[var(--segment-track)] text-[var(--faint)]'
            : low
            ? 'bg-[var(--red-soft)] text-[var(--red)]'
            : mid
            ? 'bg-[var(--amber-soft)] text-[var(--amber)]'
            : 'bg-[var(--green-soft)] text-[var(--green)]';
          const shortGroup =
            group.groupLabel === 'Claude and GPT models'
              ? 'Claude/GPT'
              : group.groupLabel === 'Gemini Models'
              ? 'Gemini'
              : group.groupLabel;
          const winLabel = quotaWindowLabel(b.window);
          return (
            <span
              key={`${group.groupLabel}-${b.bucketId}-${b.window}-${idx}`}
              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium tabular-nums ${tone}`}
              title={`${group.groupLabel} · ${windowLongLabel(b.window)} · 已用 ${usedPct}% / 剩 ${remPct}% · 来源账号：${snapshot.observed_from_email ?? '未知'} · 观测于 ${relativeTime(snapshot.observed_at, nowMs)}${b.resetTime ? ` · 重置时间 ${b.resetTime}` : ''}`}
            >
              <Clock className="w-2.5 h-2.5 shrink-0" />
              <span>
                {shortGroup} {winLabel} {b.isExpired ? '已重置' : `已用 ${usedPct}%`}
              </span>
              {!b.isExpired && b.resetInSeconds !== null && b.resetInSeconds > 0 && (
                <span className="opacity-75 font-normal">· {formatCountdown(b.resetInSeconds)}</span>
              )}
            </span>
          );
        })
      )}
      {!hasWeekly && (
        <span
          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-[var(--segment-track)] text-[var(--faint)] text-[10.5px]"
          title="当前仅采集到 5h 窗口（未含周额度），更新客户端后自动同步周限与 5h 余量"
        >
          仅 5h
        </span>
      )}
      {snapshot.mismatch_warning && (
        <span
          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-[var(--amber-soft)] text-[var(--amber)] text-[10.5px]"
          title="同池内不同账号上报的实时剩余比例存在较大差异，请在管理后台核对账号是否归属到正确的主账号池"
        >
          <ShieldAlert className="w-3 h-3" />
          余量差异待核对
        </span>
      )}
      <span className="text-[10.5px] text-[var(--faint)] tabular-nums">
        {relativeTime(snapshot.observed_at, nowMs)}
      </span>
    </div>
  );
}
