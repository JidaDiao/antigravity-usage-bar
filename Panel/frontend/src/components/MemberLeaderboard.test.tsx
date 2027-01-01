import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { RangeKey, UserOverviewItem, UserPoolBadge, UserPoolWeeklyFamilyItem } from '../types/api';
import { MemberLeaderboard } from './MemberLeaderboard';

const usage = {
  total_tokens: 105000, input_tokens: 100000, output_tokens: 5000, cache_read_tokens: 0,
  cache_share: 0, responses: 1, tool_calls: 0, user_prompts: 1,
};
const pool: UserPoolBadge = {
  pool_id: 1, pool_name: '家庭组', pool_color: 'indigo', plan_type: 'ultra_20x',
  total_tokens: 105000, pool_total_tokens: 105000, share: 1, pool_share: 1, pool_cost_share: 1,
  share_of_user: 1, weekly_quota_share: 0.0525, pool_weekly_used_fraction: 0.0525,
  pool_weekly_remaining_fraction: 0.9475, estimated_cost: null, cost_currency: 'USD',
  cost_split_mode: 'total_tokens', pool_monthly_cost: null, pool_member_count: 2, usage,
};
const gemini: UserPoolWeeklyFamilyItem = {
  family: 'gemini', label: 'Gemini', cycle_state: 'active', used_fraction: 0.0525, remaining_fraction: 0.9475,
  user_share_of_quota: 0.0525, user_share_of_used: 1, user_tokens: 105000,
};
const idle: UserPoolWeeklyFamilyItem = {
  family: 'claude_gpt', label: 'Claude / GPT', cycle_state: 'reset_idle', used_fraction: 0, remaining_fraction: 1,
  user_share_of_quota: 0, user_share_of_used: 0, user_tokens: 0,
};
const noop = () => {};

function render(pools: UserPoolBadge[], range: RangeKey = 'cycle') {
  const user: UserOverviewItem = {
    id: 1, name: '小明', color: 'coral', note: null, device_count: 1, online_device_count: 1, account_count: 1,
    subscribed_pool_count: pools.length, is_online: true, last_seen_at: null, share: 1, cost_share: 1, estimated_cost: null,
    estimated_costs_by_currency: {}, pools, top_models: [], daily_quota: null, monthly_quota: null, usage,
  };
  return renderToStaticMarkup(
    <MemberLeaderboard users={[user]} range={range} unassignedDevices={null} viewMode="users" poolCount={pools.length}
      compact showCost={false} costCurrency="USD" nowMs={0} onViewModeChange={noop} onSelectUser={noop}
      onSelectPool={noop} onOpenSetup={noop} onOpenAdminDevices={noop} />
  );
}

describe('weekly leaderboard denominator', () => {
  it.each(['week', 'cycle'] as const)('keeps a real tick with its legend in %s', (range) => {
    const html = render([pool], range);
    expect(html).toContain('虚线为人均周额度参考');
    expect(html).toContain('border-dashed');
    expect(html).toContain('width:5.25%');
  });

  it('renders both family meters and omits the idle family from share dots', () => {
    const html = render([{ ...pool, weekly_quota_share: null, weekly_by_family: [idle, gemini] }]);
    expect(html).toContain('虚线为人均周额度参考');
    expect(html.match(/border-dashed/g)).toHaveLength(1);
    expect(html).toMatch(/Gemini.*5.3%.*Claude\/GPT.*已刷新/s);
    expect(html).toContain('aria-label="Gemini 占整周 5%"');
    expect(html).not.toMatch(/占整周 —|2.6%/);
  });

  it('shows the neutral others legend and segment only when other pool members also consumed quota', () => {
    const shared = render([{ ...pool, weekly_quota_share: 0.052, pool_weekly_used_fraction: 0.1, pool_weekly_remaining_fraction: 0.9 }]);
    expect(shared).toContain('同池他人');
    expect(shared).toContain('bg-[var(--quota-others)]');
    expect(shared).toContain('background-color:var(--mc-coral)');

    const soloUsage = render([pool]);
    expect(soloUsage).not.toContain('同池他人');
    expect(soloUsage).not.toContain('bg-[var(--quota-others)]');
  });

  it('omits both ticks and legend for ambiguous, idle or non-weekly usage', () => {
    for (const html of [
      render([pool, { ...pool, pool_id: null }]), render([pool, { ...pool, pool_id: 2 }]),
      render([{ ...pool, weekly_by_family: [idle, { ...idle, family: 'gemini' }] }]),
      render([{ ...pool, pool_member_count: 1 }]), render([pool], 'today'),
    ]) {
      expect(html).not.toMatch(/border-dashed|虚线为人均周额度参考/);
    }
  });
});
