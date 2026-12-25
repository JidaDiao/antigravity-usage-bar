import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';

export interface SegmentOption<K extends string> {
  key: K;
  label: ReactNode;
  icon?: ReactNode;
  title?: string;
}

interface SegmentedControlProps<K extends string> {
  options: SegmentOption<K>[];
  value: K | null;
  onChange: (key: K) => void;
  ariaLabel: string;
  size?: 'sm' | 'md';
  className?: string;
}

/**
 * Segmented control with a sliding thumb: the selection glides between options so the
 * change of scope (time range, source, view) is visible rather than a hard swap.
 */
export function SegmentedControl<K extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  size = 'md',
  className = '',
}: SegmentedControlProps<K>) {
  const trackRef = useRef<HTMLDivElement>(null);
  const previousValue = useRef<K | null>(null);
  const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);
  const [animate, setAnimate] = useState(false);

  useLayoutEffect(() => {
    const track = trackRef.current;
    if (!track) return;
    const measure = () => {
      const active = track.querySelector<HTMLElement>('[data-active="true"]');
      if (!active) {
        setThumb(null);
        return;
      }
      setThumb({ left: active.offsetLeft, width: active.offsetWidth });
      const changed = previousValue.current !== null && previousValue.current !== value;
      const overflowed = track.scrollWidth > track.clientWidth;
      if (changed && overflowed) {
        const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        active.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: reducedMotion ? 'auto' : 'smooth' });
      }
      previousValue.current = value;
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(track);
    // Enable the glide only after the first placement so the thumb doesn't fly in on mount.
    const id = requestAnimationFrame(() => setAnimate(true));
    return () => {
      ro.disconnect();
      cancelAnimationFrame(id);
    };
  }, [value, options.length]);

  const pad = size === 'sm' ? 'px-2.5 h-7 text-[12px]' : 'px-3 h-8 text-[13px]';

  return (
    <div
      ref={trackRef}
      role="tablist"
      aria-label={ariaLabel}
      className={`relative inline-flex items-center p-[3px] rounded-[12px] bg-[var(--segment-track)] shrink-0 ${className}`}
    >
      {thumb && (
        <span
          aria-hidden="true"
          className="absolute top-[3px] bottom-[3px] rounded-[9px] bg-[var(--segment-thumb)]"
          style={{
            left: thumb.left,
            width: thumb.width,
            boxShadow: '0 1px 2px rgba(40,30,10,0.08), 0 2px 8px -2px rgba(40,30,10,0.12)',
            transition: animate
              ? 'left 320ms var(--ease-out), width 320ms var(--ease-out)'
              : 'none',
          }}
        />
      )}
      {options.map((opt) => {
        const active = opt.key === value;
        return (
          <button
            key={opt.key}
            type="button"
            role="tab"
            aria-selected={active}
            data-active={active}
            title={opt.title}
            onClick={() => onChange(opt.key)}
            className={`relative z-[1] ${pad} rounded-[9px] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer transition-colors duration-200 ${
              active ? 'text-[var(--fg)] font-semibold' : 'text-[var(--muted)] hover:text-[var(--fg)]'
            }`}
          >
            {opt.icon}
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
