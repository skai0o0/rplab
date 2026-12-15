import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useState, type ReactNode } from 'react';
import { IconGlobe, IconUsers } from './Icons';

/** Desktop layout choice: dock the map on the left and the World / cast pane on the right of the chat. */
export type Layout = { left: boolean; right: boolean; rightMode: 'world' | 'cast' };
const KEY = 'rplab.v4.layout';
const DEFAULT: Layout = { left: false, right: false, rightMode: 'cast' };

function read(): Layout {
  try {
    return { ...DEFAULT, ...(JSON.parse(localStorage.getItem(KEY) || '{}') || {}) };
  } catch {
    return DEFAULT;
  }
}

export function useLayout(): [Layout, (change: Partial<Layout>) => void] {
  const [layout, setLayout] = useState<Layout>(read);
  useEffect(() => {
    const sync = () => setLayout(read());
    window.addEventListener('rplab-layout', sync);
    window.addEventListener('storage', sync);
    return () => { window.removeEventListener('rplab-layout', sync); window.removeEventListener('storage', sync); };
  }, []);
  const update = (change: Partial<Layout>) => {
    localStorage.setItem(KEY, JSON.stringify({ ...read(), ...change }));
    window.dispatchEvent(new Event('rplab-layout'));
  };
  return [layout, update];
}

/** Sidebars dock only where the chat still keeps a readable width. */
export const DOCK_QUERY = '(min-width: 1200px)';

export function useMedia(query: string): boolean {
  const [hit, setHit] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const on = () => setHit(mq.matches);
    mq.addEventListener('change', on);
    on();
    return () => mq.removeEventListener('change', on);
  }, [query]);
  return hit;
}

/** Right pane: switch between the World panel and the cast dashboard. */
export function RightPane({ mode, onMode, world, cast }: { mode: Layout['rightMode']; onMode: (m: Layout['rightMode']) => void; world: ReactNode; cast: ReactNode }) {
  return (
    <div className="rpane">
      <div className="seg" role="tablist" aria-label="Nội dung khung phải">
        <button type="button" role="tab" aria-selected={mode === 'cast'} className={mode === 'cast' ? 'on' : ''} onClick={() => onMode('cast')}><IconUsers size={16} /> Nhân vật</button>
        <button type="button" role="tab" aria-selected={mode === 'world'} className={mode === 'world' ? 'on' : ''} onClick={() => onMode('world')}><IconGlobe size={16} /> Thế giới</button>
      </div>
      <div className="rpane-body">{mode === 'cast' ? cast : world}</div>
    </div>
  );
}

/**
 * Phone / narrow screen: the same panes slide in from their side.
 * No close button of its own: a floating one sat on top of each pane's own header controls.
 * Tap the dimmed strip beside it (or press Escape) to close.
 */
export function SideDrawer({ side, open, onClose, label, children }: { side: 'left' | 'right'; open: boolean; onClose: () => void; label: string; children: ReactNode }) {
  const reduce = useReducedMotion();
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);
  const off = side === 'left' ? '-100%' : '100%';
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="sheet-backdrop side-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
          <motion.aside className={`side-drawer side-${side}`} role="dialog" aria-label={label} onClick={e => e.stopPropagation()}
            initial={{ x: reduce ? 0 : off, opacity: reduce ? 0 : 1 }} animate={{ x: 0, opacity: 1 }} exit={{ x: reduce ? 0 : off, opacity: reduce ? 0 : 1 }}
            transition={{ type: 'spring', stiffness: 420, damping: 40 }}>
            {children}
          </motion.aside>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
