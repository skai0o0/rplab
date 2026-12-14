import { motion, useReducedMotion } from 'motion/react';
import { useState } from 'react';
import type { Message, Pack } from '../types';
import { formatRp, hueOf, initials, nameOf, NARRATOR } from '../world';
import { IconCopy, IconEye, IconRegen } from './Icons';

const spring = { type: 'spring' as const, stiffness: 520, damping: 38, mass: 0.7 };

export function Avatar({ pack, id, size = 32 }: { pack: Pack | null; id: string; size?: number }) {
  const name = nameOf(pack, id);
  const url = pack?.characters?.[id]?.meta?.avatar;
  const style = { width: size, height: size, ['--hue' as string]: String(hueOf(id)) };
  return url ? (
    <img className="avatar" src={url} alt="" style={style} />
  ) : (
    <span className="avatar avatar-text" style={style} aria-hidden>{initials(name)}</span>
  );
}

type BubbleProps = {
  pack: Pack | null;
  msg: Message;
  streaming?: boolean;
  onRegen?: () => void;
  onXray?: () => void;
};

export function Bubble(props: BubbleProps) {
  const { msg, pack, streaming } = props;
  if (!streaming && msg.speaker !== 'user' && msg.reaction_action === 'silent' && !String(msg.content || '').trim()) {
    // A silent turn has no text: one grey line, never an empty bubble.
    const who = msg.speaker === NARRATOR ? '' : nameOf(pack, msg.speaker);
    return <AmbientLine text={who ? `${who} im lặng.` : 'Không ai lên tiếng ở lượt này.'} />;
  }
  return <SpokenBubble {...props} />;
}

function SpokenBubble({ pack, msg, streaming, onRegen, onXray }: BubbleProps) {
  const reduce = useReducedMotion();
  const [held, setHeld] = useState(false);
  const mine = msg.speaker === 'user';
  const narrator = msg.speaker === NARRATOR;
  let pressTimer = 0;
  const startPress = () => { pressTimer = window.setTimeout(() => setHeld(true), 420); };
  const endPress = () => window.clearTimeout(pressTimer);
  const copy = () => navigator.clipboard?.writeText(msg.content || '');

  return (
    <motion.div
      className={`row ${mine ? 'mine' : ''} ${narrator ? 'narrator' : ''}`}
      initial={reduce ? { opacity: 0 } : { opacity: 0, y: 12, scale: 0.97 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={reduce ? { duration: 0.15 } : spring}
      onPointerDown={startPress}
      onPointerUp={endPress}
      onPointerLeave={endPress}
      onMouseLeave={() => setHeld(false)}
    >
      {!mine && !narrator && <Avatar pack={pack} id={msg.speaker} />}
      <div className={`bubble-wrap ${held ? 'held' : ''}`}>
        {!mine && !narrator && <div className="who">{nameOf(pack, msg.speaker)}</div>}
        <div className={`bubble ${streaming ? 'streaming' : ''}`}>
          {msg.content ? (
            <div className="text" dangerouslySetInnerHTML={{ __html: formatRp(msg.content) }} />
          ) : null}
        </div>
        {!streaming && (
          <div className="actions" role="toolbar" aria-label="Thao tác tin nhắn">
            {onRegen && <button type="button" onClick={onRegen} title="Tạo lại" aria-label="Tạo lại"><IconRegen size={16} /></button>}
            <button type="button" onClick={copy} title="Sao chép" aria-label="Sao chép"><IconCopy size={16} /></button>
            {onXray && <button type="button" onClick={onXray} title="X-Ray lượt này" aria-label="X-Ray lượt này"><IconEye size={16} /></button>}
          </div>
        )}
      </div>
    </motion.div>
  );
}

export function AmbientLine({ text }: { text: string }) {
  const reduce = useReducedMotion();
  return (
    <motion.div
      className="ambient"
      initial={{ opacity: 0, y: reduce ? 0 : 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22, delay: reduce ? 0 : 0.12 }}
      dangerouslySetInnerHTML={{ __html: formatRp(text) }}
    />
  );
}

export function Typing({ pack, id, label }: { pack: Pack | null; id: string | null; label?: string }) {
  return (
    <motion.div className="row typing" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={spring}>
      {id && id !== NARRATOR ? <Avatar pack={pack} id={id} /> : <span className="avatar avatar-ghost" />}
      <div className="bubble-wrap">
        {id && <div className="who">{nameOf(pack, id)}</div>}
        <div className="bubble dots" aria-label="đang gõ">
          <span /><span /><span />
        </div>
        {label && <div className="phase">{label}</div>}
      </div>
    </motion.div>
  );
}

export function SystemNote({ text, error }: { text: string; error?: boolean }) {
  return <div className={`system-note ${error ? 'error' : ''}`} dangerouslySetInnerHTML={{ __html: formatRp(text) }} />;
}
