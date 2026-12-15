import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import type { QueueView } from '../types';
import { IconClose, IconContinue, IconSpinner } from './Icons';

type Props = {
  queue: QueueView;
  /** A step is being written right now. */
  running: boolean;
  onContinue: () => void;
  onCancel: () => void;
};

/** The director's script, the steps still to come: each one leaves the list once its message is saved. */
export function QueueBar({ queue, running, onContinue, onCancel }: Props) {
  const reduce = useReducedMotion();
  const paused = !running;
  return (
    <div className={`queue-bar ${paused ? 'paused' : ''}`} role="status" aria-live="polite">
      <div className="queue-head">
        <span className="queue-title">{paused ? 'Kịch bản đang tạm dừng' : 'Kịch bản'} · còn {queue.steps.length} bước</span>
        {paused && (
          <span className="queue-actions">
            <button type="button" className="queue-btn primary" onClick={onContinue} title="Chạy tiếp từ bước đang dừng">
              <IconContinue size={15} /> Chạy tiếp
            </button>
            <button type="button" className="queue-btn" onClick={onCancel} title="Bỏ các bước còn lại">
              <IconClose size={15} /> Hủy hàng đợi
            </button>
          </span>
        )}
      </div>
      <ol className="queue-list">
        <AnimatePresence initial={false}>
          {queue.steps.map(s => {
            const active = running && s.index === queue.active_step;
            return (
              <motion.li key={`${queue.id}-${s.index}`} layout={!reduce} className={`queue-chip ${active ? 'active' : ''}`}
                initial={reduce ? { opacity: 0 } : { opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }}
                exit={reduce ? { opacity: 0 } : { opacity: 0, height: 0, marginTop: 0, paddingTop: 0, paddingBottom: 0 }}
                transition={{ duration: reduce ? 0.1 : 0.22 }}>
                <span className="queue-num">{active ? <IconSpinner size={13} /> : s.index + 1}</span>
                <span className="queue-label">{s.label}</span>
              </motion.li>
            );
          })}
        </AnimatePresence>
      </ol>
    </div>
  );
}
