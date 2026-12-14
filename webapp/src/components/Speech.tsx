import { motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { CALL_LABEL, formatSpeech, type CallStatus } from '../speech';
import { IconPhone, IconPhoneMissed, IconSms } from './Icons';

/** Typing time before each text bubble: short, a little longer for longer lines. */
const typingMs = (line: string) => Math.min(1100, 420 + line.length * 18);

/**
 * A small phone screen with the sender's name. Each "> " line is its own bubble; on a fresh
 * message the bubbles come in one by one after a short "đang soạn tin" indicator.
 * While the turn is still streaming the screen only shows the indicator.
 */
export function PhoneTexts({ sender, lines, fresh, streaming }: { sender: string; lines: string[]; fresh?: boolean; streaming?: boolean }) {
  const reduce = useReducedMotion();
  const animate = !!fresh && !reduce;
  const [shown, setShown] = useState(animate ? 0 : lines.length);
  const [typing, setTyping] = useState(animate);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!animate || streaming) return;
    if (shown >= lines.length) { setTyping(false); return; }
    setTyping(true);
    const t = window.setTimeout(() => { setTyping(false); setShown(n => n + 1); }, typingMs(lines[shown] || ''));
    return () => window.clearTimeout(t);
  }, [animate, streaming, shown, lines.length]);

  useEffect(() => {
    if (animate && shown > 0) endRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [animate, shown, typing]);

  const visible = streaming ? [] : lines.slice(0, shown);
  const showTyping = streaming || (typing && shown < lines.length);
  return (
    <div className="sp-phone" role="group" aria-label={`Tin nhắn từ ${sender}`}>
      <div className="sp-phone-head">
        <IconSms size={14} />
        <strong>{sender}</strong>
        <span>tin nhắn</span>
      </div>
      <div className="sp-phone-screen">
        {visible.map((l, i) => (
          <motion.div key={i} className="sp-sms" initial={animate ? { opacity: 0, y: 6, scale: 0.96 } : false}
            animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ type: 'spring', stiffness: 520, damping: 36 }}
            dangerouslySetInnerHTML={{ __html: formatSpeech(l) }} />
        ))}
        {showTyping && (
          <div className="sp-typing" aria-label="đang soạn tin">
            <span className="dots"><span /><span /><span /></span>
            <em>đang soạn tin</em>
          </div>
        )}
        <div ref={endRef} />
      </div>
    </div>
  );
}

/** A call card: phone icon, the caller's name and the call status; what is said sits in its own frame. */
export function CallCard({ caller, status, body, whisperAll }: { caller: string; status: CallStatus; body: string; whisperAll?: boolean }) {
  const reduce = useReducedMotion();
  return (
    <div className={`sp-call sp-call-${status}`} role="group" aria-label={`Cuộc gọi ${caller}: ${CALL_LABEL[status]}`}>
      <div className="sp-call-head">
        <span className={`sp-call-icon ${status === 'calling' && !reduce ? 'ring' : ''}`}>
          {status === 'missed' ? <IconPhoneMissed size={16} /> : <IconPhone size={16} />}
        </span>
        <span className="sp-call-who">
          <strong>{caller}</strong>
          <span className="sp-call-status">{CALL_LABEL[status]}</span>
        </span>
      </div>
      {body.trim() && <div className="sp-call-line" dangerouslySetInnerHTML={{ __html: formatSpeech(body, whisperAll) }} />}
    </div>
  );
}
