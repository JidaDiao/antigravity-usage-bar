import { useCallback, useEffect, useRef, useState } from 'react';
import { Calendar } from 'lucide-react';
import type { RangeKey, SourceFilter } from '../types/api';
import { useDismiss } from '../lib/motion';
import { SegmentedControl } from './ui/SegmentedControl';

export const RANGE_OPTIONS: { key: RangeKey; label: string }[] = [
  { key: 'cycle', label: '本期' },
  { key: '5h', label: '近 5h' },
  { key: '24h', label: '近 24h' },
  { key: 'today', label: '今天' },
  { key: 'week', label: '本周' },
  { key: '7d', label: '7 天' },
  { key: '30d', label: '30 天' },
  { key: 'month', label: '本月' },
  { key: 'all', label: '全部' },
];

const SOURCE_OPTIONS: { key: SourceFilter; label: string }[] = [
  { key: 'all', label: '全部来源' },
  { key: 'App', label: 'App' },
  { key: 'CLI', label: 'CLI' },
];

interface HistoryFilterBarProps {
  range: RangeKey;
  customFrom: string;
  customTo: string;
  source: SourceFilter;
  showTopDivider?: boolean;
  onRangeChange: (next: RangeKey) => void;
  onCustomRangeApply: (from: string, to: string) => void;
  onSourceChange: (next: SourceFilter) => void;
}

export function HistoryFilterBar({
  range,
  customFrom,
  customTo,
  source,
  showTopDivider = false,
  onRangeChange,
  onCustomRangeApply,
  onSourceChange,
}: HistoryFilterBarProps) {
  const [showCustomPicker, setShowCustomPicker] = useState(false);
  const [draftFrom, setDraftFrom] = useState(customFrom);
  const [draftTo, setDraftTo] = useState(customTo);

  const pickerRef = useRef<HTMLDivElement>(null);
  useDismiss(pickerRef, showCustomPicker, useCallback(() => setShowCustomPicker(false), []));

  useEffect(() => {
    setDraftFrom(customFrom);
    setDraftTo(customTo);
  }, [customFrom, customTo]);

  const applyCustom = () => {
    if (!draftFrom || !draftTo || draftFrom > draftTo) return;
    onCustomRangeApply(draftFrom, draftTo);
    setShowCustomPicker(false);
  };

  return (
    <section
      aria-label="历史用量筛选"
      className={`flex flex-col gap-2.5 ${showTopDivider ? 'border-t border-[var(--separator)] pt-4' : ''}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[12.5px] font-medium text-[var(--muted)]">历史用量统计</span>
      </div>

      {/* Filter rail: scrolls horizontally on phones instead of wrapping labels */}
      <div className="flex items-center gap-2 -mx-4 pl-4 pr-8 sm:mx-0 sm:px-0 scroll-rail">
        <SegmentedControl
          ariaLabel="时间范围"
          options={RANGE_OPTIONS}
          value={range === 'custom' ? null : range}
          onChange={(key) => {
            setShowCustomPicker(false);
            onRangeChange(key);
          }}
        />
        <div className="relative shrink-0">
          <button
            type="button"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={() => setShowCustomPicker((v) => !v)}
            aria-expanded={showCustomPicker}
            className={`press h-[38px] px-3 rounded-[12px] text-[13px] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer tabular-nums ${
              range === 'custom'
                ? 'bg-[var(--fg)] text-[var(--bg)] font-semibold'
                : 'bg-[var(--segment-track)] text-[var(--muted)] hover:text-[var(--fg)]'
            }`}
          >
            <Calendar className="w-3.5 h-3.5" />
            {range === 'custom' ? `${customFrom.slice(5)} ~ ${customTo.slice(5)}` : '自定义'}
          </button>
        </div>
        <span className="w-px h-5 bg-[var(--line)] shrink-0 mx-0.5" aria-hidden="true" />
        <SegmentedControl ariaLabel="来源筛选" options={SOURCE_OPTIONS} value={source} onChange={onSourceChange} />
      </div>

      {showCustomPicker && (
        <div
          ref={pickerRef}
          className="anim-pop panel-card p-3 flex flex-wrap items-center gap-2 self-start"
          style={{ boxShadow: 'var(--shadow-pop)', transformOrigin: 'top left' }}
        >
          <input
            type="date"
            value={draftFrom}
            onChange={(e) => setDraftFrom(e.target.value)}
            className="panel-input h-9 px-2.5 text-[13px] tabular-nums"
            aria-label="开始日期"
          />
          <span className="text-[13px] text-[var(--muted)]">至</span>
          <input
            type="date"
            value={draftTo}
            onChange={(e) => setDraftTo(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && applyCustom()}
            className="panel-input h-9 px-2.5 text-[13px] tabular-nums"
            aria-label="结束日期"
          />
          <button
            type="button"
            onClick={applyCustom}
            disabled={!draftFrom || !draftTo || draftFrom > draftTo}
            className="press h-9 px-4 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[13px] font-semibold disabled:opacity-40 cursor-pointer"
          >
            应用
          </button>
          {draftFrom > draftTo && <span className="text-[12px] text-[var(--red)]">开始日期不能晚于结束日期</span>}
        </div>
      )}
    </section>
  );
}
