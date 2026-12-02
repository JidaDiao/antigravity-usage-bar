import { useEffect, useRef, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { usePresence } from '../../lib/motion';

interface OverlayShellProps {
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  /** `drawer` slides from the right (bottom sheet on phones); `modal` scales in centred. */
  variant?: 'drawer' | 'modal';
  /** Max width utility for the panel, e.g. `max-w-[600px]`. */
  widthClass?: string;
  ariaLabel?: string;
}

/**
 * Shared shell for drawers and modals: enter/exit animation, Esc to close, scroll lock,
 * focus handoff, and a bottom-sheet presentation on small screens.
 */
export function OverlayShell({
  open,
  onClose,
  children,
  variant = 'drawer',
  widthClass = 'max-w-[600px]',
  ariaLabel,
}: OverlayShellProps) {
  const { mounted, state } = usePresence(open, variant === 'drawer' ? 210 : 170);
  const panelRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const dragRef = useRef<{ startY: number; dy: number } | null>(null);

  // Bottom-sheet drag handle (phones): follow the finger, dismiss past a threshold.
  const onHandleDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    dragRef.current = { startY: e.clientY, dy: 0 };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onHandleMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    const panel = panelRef.current;
    if (!drag || !panel) return;
    drag.dy = Math.max(0, e.clientY - drag.startY);
    panel.style.transform = `translateY(${drag.dy}px)`;
    panel.style.transition = 'none';
  };
  const onHandleUp = () => {
    const drag = dragRef.current;
    const panel = panelRef.current;
    dragRef.current = null;
    if (!drag || !panel) return;
    if (drag.dy > 110) {
      panel.style.transform = '';
      panel.style.transition = '';
      onCloseRef.current();
      return;
    }
    panel.style.transition = 'transform 260ms var(--ease-out)';
    panel.style.transform = 'translateY(0)';
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const previouslyFocused = document.activeElement as HTMLElement | null;
    panelRef.current?.focus({ preventScroll: true });
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = prevOverflow;
      previouslyFocused?.focus?.({ preventScroll: true });
    };
  }, [open]);

  if (!mounted) return null;

  const panel =
    variant === 'drawer' ? (
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel}
        data-state={state}
        className={`drawer-panel relative z-10 w-full ${widthClass} bg-[var(--card)] flex flex-col overflow-hidden outline-none
          h-[92dvh] mt-auto rounded-t-[22px] border-t border-[var(--line)]
          sm:h-full sm:mt-0 sm:rounded-none sm:rounded-l-[22px] sm:border-t-0 sm:border-l`}
        style={{ boxShadow: 'var(--shadow-drawer)' }}
      >
        <div
          className="sm:hidden flex justify-center pt-2.5 pb-1.5 shrink-0 touch-none cursor-grab"
          aria-hidden="true"
          onPointerDown={onHandleDown}
          onPointerMove={onHandleMove}
          onPointerUp={onHandleUp}
          onPointerCancel={onHandleUp}
        >
          <span className="h-1.5 w-11 rounded-full bg-[var(--tank-shell)]" />
        </div>
        {children}
      </div>
    ) : (
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel}
        data-state={state}
        className={`modal-panel relative z-10 w-full ${widthClass} outline-none`}
      >
        {children}
      </div>
    );

  return createPortal(
    <div
      className={`fixed inset-0 z-50 flex ${
        variant === 'drawer' ? 'justify-end items-end sm:items-stretch' : 'items-center justify-center p-4'
      }`}
    >
      <div className="overlay-layer fixed inset-0" data-state={state} onClick={onClose} aria-hidden="true" />
      {panel}
    </div>,
    document.body
  );
}
