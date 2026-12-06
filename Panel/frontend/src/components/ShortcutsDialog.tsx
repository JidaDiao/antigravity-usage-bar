import { X } from 'lucide-react';
import { OverlayShell } from './ui/OverlayShell';

const SHORTCUTS: { keys: string[]; label: string }[] = [
  { keys: ['1', '–', '8'], label: '切换时间范围（近 5h → 全部）' },
  { keys: ['R'], label: '立即刷新' },
  { keys: ['U'], label: '切换 K/M 简写与精确数值' },
  { keys: ['V'], label: '切换「按使用人 / 按订阅池」视角' },
  { keys: ['Esc'], label: '关闭抽屉或弹窗' },
  { keys: ['?'], label: '打开这份快捷键列表' },
];

export function ShortcutsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <OverlayShell open={open} onClose={onClose} variant="modal" widthClass="max-w-[420px]" ariaLabel="键盘快捷键">
      <div className="panel-card p-5" style={{ boxShadow: 'var(--shadow-pop)' }}>
        <div className="flex items-center justify-between mb-3">
          <h2 className="section-title">键盘快捷键</h2>
          <button type="button" onClick={onClose} className="press icon-btn !border-transparent" aria-label="关闭">
            <X className="w-4 h-4" />
          </button>
        </div>
        <ul className="divide-y divide-[var(--separator)]">
          {SHORTCUTS.map((s) => (
            <li key={s.label} className="flex items-center justify-between gap-4 py-2.5 text-[13px]">
              <span className="text-[var(--secondary)]">{s.label}</span>
              <span className="flex items-center gap-1 shrink-0">
                {s.keys.map((k, i) =>
                  k === '–' ? (
                    <span key={i} className="text-[var(--faint)]">–</span>
                  ) : (
                    <kbd
                      key={i}
                      className="min-w-[24px] h-6 px-1.5 inline-flex items-center justify-center rounded-[6px] border border-[var(--line)] bg-[var(--bg-tint)] text-[12px] font-sans font-semibold text-[var(--fg)]"
                    >
                      {k}
                    </kbd>
                  )
                )}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </OverlayShell>
  );
}
