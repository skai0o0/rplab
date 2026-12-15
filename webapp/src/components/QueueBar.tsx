import { useEffect, useRef } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import type { QueueView } from '../types';
import { IconChevron, IconClose, IconContinue, IconSpinner } from './Icons';

type Props = {
  queue: QueueView;
  /** A step is being written right now. */
  running: boolean;
  onContinue: () => void;
  onCancel: () => void;
};

/** The director's script as one row of chips: each step leaves the row once its message is saved. */
export function QueueBar({ queue, running, onContinue, onCancel }: Props) {
  const reduce = useReducedMotion();
  const paused = !running;
  const rowRef = useRef<HTMLOListElement>(null);
  const first = queue.steps[0]?.index;
  // The row always starts at the step that plays next.
  useEffect(() => { rowRef.current?.scrollTo({ left: 0, behavior: reduce ? 'auto' : 'smooth' }); }, [first, reduce]);
  return (
    <div className={`queue-bar ${paused ? 'paused' : ''}`} role="status" aria-live="polite"
      aria-label={`${paused ? 'Kịch bản đang tạm dừng' : 'Kịch bản'}, còn ${queue.steps.length} bước`}>
      <span className="queue-count" title={paused ? 'Kịch bản đang tạm dừng' : 'Các bước còn lại của kịch bản'}>
        {paused ? 'Dừng' : 'Còn'} {queue.steps.length}
      </span>
      <ol className="queue-list" ref={rowRef}>
        <AnimatePresence initial={false}>
          {queue.steps.map((s, i) => {
            const active = running && s.index === queue.active_step;
            return (
              <motion.li key={`${queue.id}-${s.index}`} layout={!reduce} className={`queue-chip ${active ? 'active' : ''}`} title={s.label}
                initial={reduce ? { opacity: 0 } : { opacity: 0, x: 8 }} animate={{ opacity: 1, x: 0 }}
                exit={reduce ? { opacity: 0 } : { opacity: 0, width: 0, paddingLeft: 0, paddingRight: 0 }}
                transition={{ duration: reduce ? 0.1 : 0.22 }}>
                {i > 0 && <span className="queue-sep"><IconChevron size={12} /></span>}
                <span className="queue-num">{active ? <IconSpinner size={13} /> : s.index + 1}</span>
                <span className="queue-label"><StepLabel label={s.label} /></span>
              </motion.li>
            );
          })}
        </AnimatePresence>
      </ol>
      {paused && (
        <span className="queue-actions">
          <button type="button" className="queue-btn primary" onClick={onContinue} title="Chạy tiếp từ bước đang dừng" aria-label="Chạy tiếp">
            <IconContinue size={15} /><span className="queue-btn-text">Chạy tiếp</span>
          </button>
          <button type="button" className="queue-btn" onClick={onCancel} title="Hủy hàng đợi: bỏ các bước còn lại" aria-label="Hủy hàng đợi">
            <IconClose size={15} /><span className="queue-btn-text">Hủy</span>
          </button>
        </span>
      )}
    </div>
  );
}

/** 'Who · where → what'. On a phone the place is dropped, and steps after the next one show only who (the tooltip keeps all). */
function StepLabel({ label }: { label: string }) {
  const dot = label.indexOf(' · ');
  const arrow = label.indexOf(' → ', dot + 1);
  if (dot < 0 || arrow < 0) return <>{label}</>;
  return (
    <>
      <span className="queue-who">{label.slice(0, dot)}</span>
      <span className="queue-where"> · {label.slice(dot + 3, arrow)}</span>
      <span className="queue-what"> → {label.slice(arrow + 3)}</span>
    </>
  );
}
