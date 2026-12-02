import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

/** Tracks the user's reduced-motion preference so JS-driven animations can opt out. */
export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = () => setReduced(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return reduced;
}

const easeOutExpo = (t: number) => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * t));

/**
 * Tweens a number towards `target`. Starts from 0 on first mount (the "charge-up" moment)
 * and from the previous value afterwards, so refreshes read as change rather than a jump.
 */
export function useTweenedNumber(target: number, durationMs = 700): number {
  const reduced = usePrefersReducedMotion();
  const [display, setDisplay] = useState<number>(reduced ? target : 0);
  const fromRef = useRef<number>(reduced ? target : 0);
  const frameRef = useRef<number | null>(null);

  useEffect(() => {
    if (reduced || !Number.isFinite(target)) {
      fromRef.current = target;
      setDisplay(target);
      return;
    }
    const from = fromRef.current;
    if (from === target) return;
    const start = performance.now();
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / durationMs);
      const value = from + (target - from) * easeOutExpo(t);
      fromRef.current = value;
      setDisplay(value);
      if (t < 1) {
        frameRef.current = requestAnimationFrame(step);
      } else {
        fromRef.current = target;
        setDisplay(target);
      }
    };
    frameRef.current = requestAnimationFrame(step);
    return () => {
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    };
  }, [target, durationMs, reduced]);

  return display;
}

/**
 * Keeps children mounted while an exit animation plays.
 * Returns whether to render and the data-state value for CSS (`open` | `closing`).
 */
export function usePresence(open: boolean, exitMs = 220): { mounted: boolean; state: 'open' | 'closing' } {
  const [mounted, setMounted] = useState(open);
  const [state, setState] = useState<'open' | 'closing'>('open');

  useEffect(() => {
    if (open) {
      setMounted(true);
      setState('open');
      return;
    }
    if (!mounted) return;
    setState('closing');
    const id = window.setTimeout(() => setMounted(false), exitMs);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, exitMs]);

  return { mounted, state };
}

/** Closes a popover when clicking outside of it or pressing Escape. */
export function useDismiss(ref: RefObject<HTMLElement | null>, open: boolean, onDismiss: () => void) {
  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onDismiss();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onDismiss();
    };
    document.addEventListener('pointerdown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [ref, open, onDismiss]);
}

/**
 * FLIP reorder animation: children marked with `data-flip-key` glide from their previous
 * position when the list order changes (sorting, view switches) instead of jumping.
 */
export function useFlip(containerRef: RefObject<HTMLElement | null>, orderKey: string) {
  const positions = useRef<Map<string, number>>(new Map());
  const reduced = usePrefersReducedMotion();

  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const items = Array.from(container.querySelectorAll<HTMLElement>(':scope > [data-flip-key]'));
    // Positions are relative to the container so scrolling between reorders doesn't fake movement.
    const originTop = container.getBoundingClientRect().top;
    const next = new Map<string, number>();
    for (const el of items) {
      const key = el.dataset.flipKey as string;
      const top = el.getBoundingClientRect().top - originTop;
      next.set(key, top);
      const prevTop = positions.current.get(key);
      if (!reduced && prevTop !== undefined && Math.abs(prevTop - top) > 1) {
        el.animate(
          [{ transform: `translateY(${prevTop - top}px)` }, { transform: 'translateY(0)' }],
          { duration: 360, easing: 'cubic-bezier(0.16, 1, 0.3, 1)' }
        );
      }
    }
    positions.current = next;
  }, [containerRef, orderKey, reduced]);
}
