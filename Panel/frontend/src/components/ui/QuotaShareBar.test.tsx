import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { computeFairShareReference } from '../../lib/quota';
import { computeQuotaBarSegments, QuotaBarLegend, QuotaShareBar } from './QuotaShareBar';

describe('computeQuotaBarSegments', () => {
  it('splits member, others, and remaining cleanly along the 0..100% weekly track', () => {
    const seg = computeQuotaBarSegments(0.0516, 0.1);
    expect(seg.member).toBeCloseTo(0.0516, 6);
    expect(seg.others).toBeCloseTo(0.0484, 6);
    expect(seg.remaining).toBeCloseTo(0.9, 6);
    expect(seg.hasOthers).toBe(true);
    expect(seg.memberWidthPct).toBeCloseTo(5.16, 4);
    expect(seg.othersWidthPct).toBeCloseTo(4.84, 4);
    expect(seg.memberWidthPct + seg.othersWidthPct).toBeCloseTo(10, 4);
  });

  it('omits others when member accounts for all pool usage or exceeds lagged poolUsed', () => {
    const solo = computeQuotaBarSegments(0.0525, 0.0525);
    expect(solo.hasOthers).toBe(false);
    expect(solo.memberWidthPct).toBe(5.25);
    expect(solo.othersWidthPct).toBe(0);

    const lagged = computeQuotaBarSegments(0.12, 0.1);
    expect(lagged.hasOthers).toBe(false);
    expect(lagged.others).toBe(0);
    expect(lagged.poolUsed).toBe(0.12);
    expect(lagged.memberWidthPct).toBeCloseTo(12, 4);
  });

  it('handles zero member usage with positive others and never overflows 100%', () => {
    const zeroMember = computeQuotaBarSegments(0, 0.15);
    expect(zeroMember.memberWidthPct).toBe(0);
    expect(zeroMember.hasOthers).toBe(true);
    expect(zeroMember.othersWidthPct).toBeCloseTo(15, 4);

    const tiny = computeQuotaBarSegments(0.001, 0.003);
    expect(tiny.memberWidthPct).toBe(0.8);
    expect(tiny.othersWidthPct).toBe(0.6);

    const nearFull = computeQuotaBarSegments(0.996, 1);
    expect(nearFull.memberWidthPct + nearFull.othersWidthPct).toBeLessThanOrEqual(100);
  });
});

describe('QuotaShareBar and QuotaBarLegend', () => {
  it('renders highlighted user segment in user color separated from neutral gray others segment', () => {
    const html = renderToStaticMarkup(
      <QuotaShareBar
        memberFraction={0.052}
        poolUsedFraction={0.1}
        color="var(--mc-emerald)"
        fairShare={computeFairShareReference(3)}
        title="本人占整周 5.2% · 同池他人 4.8%"
      />
    );
    expect(html).toContain('background-color:var(--mc-emerald)');
    expect(html).toContain('bg-[var(--quota-others)]');
    expect(html).toContain('border-l border-[var(--card)]/90');
    expect(html).toContain('border-dashed');
  });

  it('omits others segment when only the member used quota', () => {
    const html = renderToStaticMarkup(
      <QuotaShareBar memberFraction={0.0525} poolUsedFraction={0.0525} color="var(--mc-emerald)" />
    );
    expect(html).toContain('width:5.25%');
    expect(html).not.toContain('bg-[var(--quota-others)]');
  });

  it('renders legend items matching only active visual cues without adding border-dashed ticks', () => {
    const withOthers = renderToStaticMarkup(
      <QuotaBarLegend
        memberLabel="本人占整周"
        memberColor="var(--mc-emerald)"
        showOthers
        fairShare={computeFairShareReference(3)}
      />
    );
    expect(withOthers).toContain('background-color:var(--mc-emerald)');
    expect(withOthers).toContain('同池他人');
    expect(withOthers).toContain('虚线为人均参考 33.3%');
    expect(withOthers).not.toContain('border-dashed');

    const withoutOthers = renderToStaticMarkup(
      <QuotaBarLegend memberLabel="彩色 = 本人占整周" showOthers={false} />
    );
    expect(withoutOthers).not.toContain('同池他人');
  });
});
