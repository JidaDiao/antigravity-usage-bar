import { Laptop, Lock, Terminal } from 'lucide-react';
import type { DeviceItem, ModelBreakdownItem, SourceBreakdownItem } from '../types/api';
import {
  accountRoleLabel,
  detectModelFamily,
  familyColorVar,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
  relativeTime,
} from '../lib/format';

interface BreakdownSectionProps {
  models: ModelBreakdownItem[];
  sources: SourceBreakdownItem[];
  devices: DeviceItem[];
  compact: boolean;
  nowMs: number;
  onSelectUser: (userId: number) => void;
  onOpenAdminDevices: () => void;
}

export function BreakdownSection({
  models,
  sources,
  devices,
  compact,
  nowMs,
  onSelectUser,
  onOpenAdminDevices,
}: BreakdownSectionProps) {
  return (
    <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
      {/* Global Model Breakdown */}
      <div className="panel-card overflow-hidden flex flex-col">
        <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between">
          <div>
            <h2 className="text-[14px] font-semibold tracking-tight">模型用量排行</h2>
            <p className="text-[12px] text-[var(--muted)]">按模型家族着色，统计当前范围内全组总消耗</p>
          </div>
          <span className="text-[11.5px] text-[var(--faint)] tabular-nums">{models.length} 个模型</span>
        </div>

        {models.length === 0 ? (
          <div className="p-8 text-center text-[12.5px] text-[var(--faint)]">暂无模型调用记录</div>
        ) : (
          <div className="divide-y divide-[var(--separator)] flex-1">
            {models.map((item) => {
              const family = detectModelFamily(item.model, item.display_name);
              const color = familyColorVar(family);
              return (
                <div
                  key={`${item.model ?? '__null__'}-${item.display_name}`}
                  className="px-5 py-3 space-y-1.5"
                  title={item.model ?? '原始模型 ID 为空'}
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="w-2 h-2 rounded-full shrink-0"
                        style={{ backgroundColor: color }}
                      />
                      <span className="text-[13px] font-medium text-[var(--fg)] truncate">
                        {item.display_name}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0 tabular-nums">
                      <span
                        className="text-[13px] font-semibold text-[var(--fg)]"
                        title={`精确值：${formatExact(item.total_tokens)}`}
                      >
                        {formatTokens(item.total_tokens, compact)}
                      </span>
                      <span className="text-[11.5px] text-[var(--muted)] w-11 text-right">
                        {formatPercent(item.share)}
                      </span>
                    </div>
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden">
                    <div
                      className="h-full rounded-full transition-all duration-300"
                      style={{
                        width: `${Math.max(item.share * 100, item.total_tokens > 0 ? 1.2 : 0)}%`,
                        backgroundColor: color,
                      }}
                    />
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-[var(--faint)] tabular-nums">
                    <span>
                      入 {formatTokens(item.input_tokens, compact)} · 出 {formatTokens(item.output_tokens, compact)} ·
                      缓存 {formatPercent(item.cache_share)}
                    </span>
                    <span>
                      {formatExact(item.responses)} 调用 · {formatExact(item.tool_calls)} 工具
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Right Column: Source Split + Decoupled Device Fleet */}
      <div className="flex flex-col gap-4">
        <div className="panel-card overflow-hidden">
          <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between">
            <div>
              <h2 className="text-[14px] font-semibold tracking-tight">来源拆分（App / CLI）</h2>
              <p className="text-[12px] text-[var(--muted)]">桌面客户端与命令行工具的用量占比</p>
            </div>
          </div>
          {sources.length === 0 ? (
            <div className="p-6 text-center text-[12.5px] text-[var(--faint)]">暂无来源记录</div>
          ) : (
            <div className="p-5 space-y-3">
              {sources.map((src) => {
                const isApp = src.source === 'App';
                const color = isApp ? 'var(--accent)' : 'var(--tok-output)';
                return (
                  <div key={src.source} className="space-y-1.5">
                    <div className="flex items-center justify-between text-[13px] tabular-nums">
                      <span className="inline-flex items-center gap-2 font-medium text-[var(--fg)]">
                        {isApp ? (
                          <Laptop className="w-3.5 h-3.5 text-[var(--accent)]" />
                        ) : (
                          <Terminal className="w-3.5 h-3.5 text-[var(--tok-output)]" />
                        )}
                        {src.source}
                      </span>
                      <span className="flex items-center gap-2">
                        <strong className="font-semibold">{formatTokens(src.total_tokens, compact)}</strong>
                        <span className="text-[11.5px] text-[var(--muted)] w-11 text-right">
                          {formatPercent(src.share)}
                        </span>
                      </span>
                    </div>
                    <div className="h-1.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden">
                      <div
                        className="h-full rounded-full transition-all duration-300"
                        style={{
                          width: `${Math.max(src.share * 100, src.total_tokens > 0 ? 1.5 : 0)}%`,
                          backgroundColor: color,
                        }}
                      />
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-[var(--faint)] tabular-nums">
                      <span>缓存 {formatPercent(src.cache_share)}</span>
                      <span>
                        {formatExact(src.responses)} 调用 · {formatExact(src.tool_calls)} 工具 · 提问{' '}
                        {formatExact(src.user_prompts)}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Device Fleet Health (Decoupled Triplet: User + Account + Pool) */}
        <div className="panel-card overflow-hidden flex-1">
          <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between">
            <div>
              <h2 className="text-[14px] font-semibold tracking-tight">设备归属与登录状态</h2>
              <p className="text-[12px] text-[var(--muted)]">每台设备的「使用人 · 登录账号 · 所属主账号池」一览</p>
            </div>
            <span className="text-[11.5px] text-[var(--faint)] tabular-nums">{devices.length} 台设备</span>
          </div>
          {devices.length === 0 ? (
            <div className="p-6 text-center text-[12.5px] text-[var(--faint)]">暂无在线设备</div>
          ) : (
            <div className="divide-y divide-[var(--separator)] max-h-[380px] overflow-y-auto">
              {devices.map((dev) => (
                <button
                  key={dev.device_id}
                  type="button"
                  onClick={() => (dev.user_id !== null ? onSelectUser(dev.user_id) : onOpenAdminDevices())}
                  className="w-full text-left px-5 py-3 hover:bg-[var(--hover)] transition-colors flex items-center justify-between gap-3 cursor-pointer"
                >
                  <div className="flex items-start gap-2.5 min-w-0">
                    <span
                      className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${
                        dev.is_online ? 'bg-[var(--green)]' : 'bg-[var(--faint)]/60'
                      }`}
                    />
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-[12.5px] font-medium text-[var(--fg)] truncate">
                          {dev.display_name}
                        </span>
                        <span className="text-[10px] px-1.5 py-0.2 rounded bg-[var(--segment-track)] text-[var(--muted)] uppercase shrink-0">
                          {dev.platform}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 text-[10.5px] px-1.5 py-0.2 rounded shrink-0 ${
                            dev.user_id !== null
                              ? 'bg-[var(--segment-track)] text-[var(--secondary)]'
                              : 'bg-[var(--amber-soft)] text-[var(--amber)] font-medium'
                          }`}
                        >
                          <span
                            className="w-1.5 h-1.5 rounded-full"
                            style={{ backgroundColor: memberColorVar(dev.user_color) }}
                          />
                          {dev.user_name}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5 text-[11px] text-[var(--faint)] flex-wrap">
                        {dev.is_manual_account && (
                          <span title="管理员人工锁定账号">
                            <Lock className="w-2.5 h-2.5 text-[var(--accent)]" />
                          </span>
                        )}
                        <span className="truncate max-w-[190px]">
                          {dev.account_email ?? '未识别账号'}
                        </span>
                        {dev.account_email && dev.account_role !== 'unknown' && (
                          <span className="text-[10px] px-1 rounded bg-[var(--segment-track)] text-[var(--muted)]">
                            {accountRoleLabel(dev.account_role)}
                          </span>
                        )}
                        {dev.pool_name ? (
                          <span className="inline-flex items-center gap-1 text-[10.5px] text-[var(--secondary)]">
                            <span
                              className="w-1.5 h-1.5 rounded-full"
                              style={{ backgroundColor: memberColorVar(dev.pool_color) }}
                            />
                            {dev.pool_name}
                          </span>
                        ) : dev.account_role === 'standalone' ? (
                          <span className="text-[var(--muted)]">独立账号</span>
                        ) : (
                          <span className="text-[var(--amber)]/90">未归池</span>
                        )}
                      </div>
                    </div>
                  </div>
                  <div className="text-right shrink-0 tabular-nums">
                    <div className="text-[12.5px] font-medium text-[var(--secondary)]">
                      {formatTokens(dev.usage.total_tokens, compact)}
                    </div>
                    <div className="text-[11px] text-[var(--faint)]">
                      {relativeTime(dev.last_received_at, nowMs)}
                    </div>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
