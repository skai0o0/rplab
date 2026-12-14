import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import type { Message, Pack, SimState } from '../types';
import { formatClock, formatDate, nameOf, placeName, presentHere, shortName, userLocation } from '../world';
import { Avatar } from './Bubbles';
import { IconClock, IconClose, IconEar, IconMap } from './Icons';

/** Thin strip on top: "14:05 · Căn tin · Vy, Khánh". Tap opens who is here / who heard. */
export function SceneStrip({ pack, state, lastUser }: { pack: Pack | null; state: SimState | null; lastUser?: Message }) {
  const reduce = useReducedMotion();
  const [open, setOpen] = useState(false);
  const here = presentHere(pack, state);
  const loc = userLocation(state);
  const place = state?.entities?.user?.transit ? `Đang tới ${placeName(pack, state, state.entities.user.transit.to)}` : placeName(pack, state, loc);
  const clock = formatClock(state?.clock);
  const muted = new Set(state?.director_muted || []);
  const heard = (lastUser?.witnesses || []).filter(w => w !== 'user');

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  // Cut-scene fade when the place or the day part jumps.
  const [cut, setCut] = useState(0);
  const prev = useRef({ loc, hour: state?.clock?.hour ?? 0, min: (state?.clock?.hour ?? 0) * 60 + (state?.clock?.minute ?? 0) });
  useEffect(() => {
    const min = (state?.clock?.hour ?? 0) * 60 + (state?.clock?.minute ?? 0);
    const jumped = prev.current.loc !== loc || Math.abs(min - prev.current.min) >= 60;
    if (prev.current.loc && jumped) setCut(c => c + 1);
    prev.current = { loc, hour: state?.clock?.hour ?? 0, min };
  }, [loc, state?.clock?.hour, state?.clock?.minute]);

  return (
    <>
      <button type="button" className="scene-strip" onClick={() => setOpen(true)} aria-label="Xem chi tiết cảnh">
        <AnimatePresence mode="popLayout" initial={false}>
          <motion.span key={clock} className="strip-time" initial={{ y: reduce ? 0 : -10, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: reduce ? 0 : 10, opacity: 0 }} transition={{ duration: 0.2 }}>
            {clock}
          </motion.span>
        </AnimatePresence>
        <span className="dot-sep">·</span>
        <AnimatePresence mode="popLayout" initial={false}>
          <motion.span key={place} className="strip-place" initial={{ opacity: 0, x: reduce ? 0 : 8 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: reduce ? 0 : -8 }} transition={{ duration: 0.2 }}>
            {place}
          </motion.span>
        </AnimatePresence>
        <span className="strip-people">
          <AnimatePresence initial={false}>
            {here.slice(0, 5).map(id => (
              <motion.span key={id} layout className={`strip-avatar ${muted.has(id) ? 'muted' : ''}`}
                initial={{ opacity: 0, scale: 0.6, x: reduce ? 0 : 10 }} animate={{ opacity: 1, scale: 1, x: 0 }}
                exit={{ opacity: 0, scale: 0.6, x: reduce ? 0 : -10 }} transition={{ type: 'spring', stiffness: 500, damping: 34 }}>
                <Avatar pack={pack} id={id} size={22} />
              </motion.span>
            ))}
          </AnimatePresence>
          {here.length > 5 && <span className="more">+{here.length - 5}</span>}
        </span>
      </button>

      <AnimatePresence>
        {cut > 0 && (
          <motion.div key={cut} className="cut-fade" initial={{ opacity: 0.85 }} animate={{ opacity: 0 }} transition={{ duration: reduce ? 0.15 : 0.6, ease: 'easeOut' }} />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {open && (
          <motion.div className="sheet-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setOpen(false)}>
            <motion.div className="sheet" role="dialog" aria-label="Chi tiết cảnh" onClick={e => e.stopPropagation()}
              initial={{ y: reduce ? 0 : 40, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: reduce ? 0 : 40, opacity: 0 }}
              transition={{ type: 'spring', stiffness: 420, damping: 36 }}>
              <div className="sheet-head">
                <strong>Cảnh hiện tại</strong>
                <button type="button" className="icon-btn" onClick={() => setOpen(false)} aria-label="Đóng"><IconClose /></button>
              </div>
              <p className="sheet-line"><IconClock size={16} /> {clock} {formatDate(state?.clock)}</p>
              <p className="sheet-line"><IconMap size={16} /> {place}</p>
              <h4>Có mặt</h4>
              {here.length ? (
                <ul className="people">
                  {here.map(id => (
                    <li key={id}><Avatar pack={pack} id={id} size={26} /> {nameOf(pack, id)}
                      {muted.has(id) && <span className="tag">đang im lặng</span>}
                      {state?.entities?.[id]?.mood && state.entities[id].mood !== 'normal' && <span className="tag">{state.entities[id].mood}</span>}
                    </li>
                  ))}
                </ul>
              ) : <p className="muted">Không có ai khác ở đây.</p>}
              <h4><IconEar size={16} /> Nghe được câu vừa rồi của bạn</h4>
              <p className="muted">{heard.length ? heard.map(id => shortName(pack, id)).join(', ') : 'Không ai.'}</p>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  );
}
