import { useEffect, useRef, useState } from 'react';
import { useTweenedNumber } from '../../lib/motion';

interface AnimatedNumberProps {
  value: number;
  format: (value: number) => string;
  className?: string;
  title?: string;
  durationMs?: number;
  /** Briefly highlight the value when it changes after the first render (e.g. auto refresh). */
  flashOnChange?: boolean;
}

/** Number that counts towards its new value and optionally flashes when data refreshes. */
export function AnimatedNumber({
  value,
  format,
  className = '',
  title,
  durationMs = 700,
  flashOnChange = false,
}: AnimatedNumberProps) {
  const display = useTweenedNumber(value, durationMs);
  const prevRef = useRef(value);
  const [flashKey, setFlashKey] = useState(0);

  useEffect(() => {
    if (flashOnChange && prevRef.current !== value) setFlashKey((k) => k + 1);
    prevRef.current = value;
  }, [value, flashOnChange]);

  return (
    <span key={flashKey} className={`${flashKey > 0 ? 'anim-flash' : ''} ${className}`} title={title}>
      {format(Math.round(display))}
    </span>
  );
}
