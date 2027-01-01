import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { UserPoolBadge } from '../types/api';
import { MemberPoolsSection } from './MemberDrawer';

const usage = {
  total_tokens: 601_400_000,
  input_tokens: 40_780_000,
  output_tokens: 5_960_000,
  cache_read_tokens: 554_700_000,
  cache_share: 0.932,
  responses: 3675,
  tool_calls: 5376,
  user_prompts: 318,
};

const sharedPool: UserPoolBadge = {
  pool_id: 1,
  pool_name: 'Ultra 20x',
  pool_color: 'indigo',
  plan_type: 'ultra',
  total_tokens: 601_400_000,
  pool_total_tokens: 1_165_000_000,
  share: 0.516,
  pool_share: 0.516,
  pool_cost_share: 0.516,
  share_of_user: 1,
  weekly_quota_share: 0.0516,
  pool_weekly_used_fraction: 0.1,
  pool_weekly_remaining_fraction: 0.9,
  estimated_cost: null,
  cost_currency: 'USD',
  cost_split_mode: 'total_tokens',
  pool_monthly_cost: null,
  pool_member_count: 3,
  usage,
};

describe('MemberPoolsSection', () => {
  it('colors the weekly progress bar with the member color (not the pool color) and pairs it with an explicit legend', () => {
    const html = renderToStaticMarkup(
      <MemberPoolsSection
        userColorToken="emerald"
        subscribedPoolCount={1}
        pools={[sharedPool]}
        compact
      />
    );

    // Pool identity dot keeps the pool color, while the member's progress segment & legend use the member's color.
    expect(html).toContain('background-color:var(--mc-indigo)');
    expect(html).toContain('width:5.16%;background-color:var(--mc-emerald)');
    expect(html).not.toContain('width:5.16%;background-color:var(--mc-indigo)');
    expect(html).toContain('bg-[var(--quota-others)]');

    // Clear separation between pool-used share and full-week quota breakdown.
    expect(html).toContain('占池已用');
    expect(html).toContain('51.6%');
    expect(html).toContain('601.4M / 1.17B');
    expect(html).toContain('本人占整周 5.2%');
    expect(html).toContain('同池他人 4.8%');
    expect(html).toContain('人均 33.3%');
    expect(html).toContain('池周余 90%');
    expect(html).not.toContain('主显占总用量');
  });

  it('omits the others legend and segment when no one else has used quota yet', () => {
    const html = renderToStaticMarkup(
      <MemberPoolsSection
        userColorToken="emerald"
        subscribedPoolCount={1}
        pools={[{ ...sharedPool, pool_weekly_used_fraction: 0.0516, pool_weekly_remaining_fraction: 0.9484 }]}
        compact
      />
    );

    expect(html).toContain('本人占整周 5.2%');
    expect(html).not.toContain('同池他人');
    expect(html).not.toContain('bg-[var(--quota-others)]');
  });

  it('uses the member color on the non-weekly fallback bar too', () => {
    const html = renderToStaticMarkup(
      <MemberPoolsSection
        userColorToken="emerald"
        subscribedPoolCount={1}
        pools={[{ ...sharedPool, weekly_quota_share: null, pool_weekly_used_fraction: null, pool_weekly_remaining_fraction: null }]}
        compact
      />
    );

    expect(html).toContain('width:51.6%;background-color:var(--mc-emerald)');
    expect(html).not.toContain('width:51.6%;background-color:var(--mc-indigo)');
  });
});
