import { motion, useReducedMotion } from 'motion/react';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Message, Pack } from '../types';
import { formatRp, hueOf, initials, nameOf, NARRATOR } from '../world';
import { parseSpeech, formatSpeech } from '../speech';
import { IconCopy, IconEye, IconPen, IconRegen, IconTrash } from './Icons';
import { CallCard, PhoneTexts } from './Speech';
import { DebugPanel, turnCost, type PhaseStep } from './Debug';

const spring = { type: 'spring' as const, stiffness: 520, damping: 38, mass: 0.7 };

export function Avatar({ pack, id, size = 32 }: { pack: Pack | null; id: string; size?: number }) {
  const name = nameOf(pack, id);
  const url = pack?.characters?.[id]?.meta?.avatar;
  const [broken, setBroken] = useState<string | null>(null);
  const style = { width: size, height: size, ['--hue' as string]: String(hueOf(id)) };
  return url && broken !== url ? (
    <img className="avatar" src={url} alt="" style={style} decoding="async" onError={() => setBroken(url)} />
  ) : (
    <span className="avatar avatar-text" style={style} aria-hidden>{initials(name)}</span>
  );
}

type BubbleProps = {
  pack: Pack | null;
  msg: Message;
  streaming?: boolean;
  /** New since the chat was opened: text messages play in one by one. */
  fresh?: boolean;
  /** Debug mode: model, thinking, decisions and cost under each character's message. */
  debug?: boolean;
  steps?: PhaseStep[];
  onRegen?: () => void;
  onXray?: () => void;
  /** Save new text for this message; rejects with a readable error. */
  onEdit?: (content: string) => Promise<void>;
  /** Remove this message from the session; rejects with a readable error. */
  onDelete?: () => Promise<void>;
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

function SpokenBubble({ pack, msg, streaming, fresh, debug, steps, onRegen, onXray, onEdit, onDelete }: BubbleProps) {
  const reduce = useReducedMotion();
  const [held, setHeld] = useState(false);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [delError, setDelError] = useState('');
  const remove = async () => {
    if (!onDelete || !confirm(mine ? 'Xoá tin này của bạn?' : `Xoá tin này của ${nameOf(pack, msg.speaker)}?`)) return;
    setHeld(false);
    setDeleting(true);
    setDelError('');
    try {
      await onDelete();
    } catch (e) {
      setDelError((e as Error).message || 'Không xoá được.');
      setDeleting(false);
    }
  };
  const mine = msg.speaker === 'user';
  const narrator = msg.speaker === NARRATOR;
  let pressTimer = 0;
  const startPress = () => { pressTimer = window.setTimeout(() => setHeld(true), 420); };
  const endPress = () => window.clearTimeout(pressTimer);
  const copy = () => navigator.clipboard?.writeText(msg.content || '');
  // Characters' text messages, calls, whispers, thoughts and shouts; the player's own lines stay plain.
  const segments = useMemo(() => (mine ? null : parseSpeech(msg.content || '', msg.delivery_state)), [mine, msg.content, msg.delivery_state]);
  const whisperAll = msg.delivery_state === 'private_whisper';
  const who = narrator ? 'Tin nhắn' : nameOf(pack, msg.speaker);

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
        {editing && onEdit ? (
          <EditBox initial={msg.content || ''} onCancel={() => setEditing(false)}
            onSave={async text => { await onEdit(text); setEditing(false); }} />
        ) : segments && segments.some(s => s.kind !== 'text') ? (
          <div className="sp-stack">
            {segments.map((seg, k) => seg.kind === 'sms' ? (
              <PhoneTexts key={k} sender={who} lines={seg.lines} fresh={fresh} streaming={streaming} />
            ) : seg.kind === 'call' ? (
              <CallCard key={k} caller={who} status={seg.status} body={seg.body} whisperAll={whisperAll} />
            ) : (
              <div key={k} className={`bubble ${streaming ? 'streaming' : ''}`}>
                <div className="text" dangerouslySetInnerHTML={{ __html: formatSpeech(seg.text, whisperAll) }} />
              </div>
            ))}
          </div>
        ) : (
          <div className={`bubble ${streaming ? 'streaming' : ''}`}>
            {msg.content ? (
              <div className="text" dangerouslySetInnerHTML={{ __html: mine ? formatRp(msg.content) : formatSpeech(msg.content, whisperAll) }} />
            ) : null}
          </div>
        )}
        {!mine && debug && <DebugPanel pack={pack} msg={msg} steps={streaming ? steps : undefined} live={streaming} />}
        {!mine && !debug && !streaming && turnCost(msg) != null && <div className="msg-cost" title="Chi phí lượt này">${turnCost(msg)!.toFixed(5)}</div>}
        {!streaming && !editing && (
          <div className="actions" role="toolbar" aria-label="Thao tác tin nhắn">
            {onEdit && <button type="button" onClick={() => { setHeld(false); setEditing(true); }} title="Chỉnh sửa" aria-label="Chỉnh sửa"><IconPen size={16} /></button>}
            {onRegen && <button type="button" onClick={onRegen} title="Tạo lại" aria-label="Tạo lại"><IconRegen size={16} /></button>}
            <button type="button" onClick={copy} title="Sao chép" aria-label="Sao chép"><IconCopy size={16} /></button>
            {onXray && <button type="button" onClick={onXray} title="X-Ray lượt này" aria-label="X-Ray lượt này"><IconEye size={16} /></button>}
            {onDelete && <button type="button" className="danger" onClick={remove} disabled={deleting} title="Xoá tin" aria-label="Xoá tin"><IconTrash size={16} /></button>}
          </div>
        )}
        {delError && <div className="del-error" role="alert">{delError}</div>}
      </div>
    </motion.div>
  );
}

function EditBox({ initial, onSave, onCancel }: { initial: string; onSave: (text: string) => Promise<void>; onCancel: () => void }) {
  const [text, setText] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const ref = useRef<HTMLTextAreaElement>(null);
  const fit = () => {
    const el = ref.current;
    if (el) { el.style.height = 'auto'; el.style.height = Math.min(el.scrollHeight, 420) + 'px'; }
  };
  useEffect(() => { fit(); ref.current?.focus(); }, []);
  const save = async () => {
    const t = text.trim();
    if (!t || saving) return;
    if (t === initial.trim()) return onCancel();
    setSaving(true);
    setError('');
    try {
      await onSave(t);
    } catch (e) {
      setError((e as Error).message || 'Không lưu được.');
      setSaving(false);
    }
  };
  return (
    <div className="edit-box">
      <textarea ref={ref} value={text} disabled={saving} aria-label="Nội dung tin nhắn"
        onChange={e => { setText(e.target.value); fit(); }}
        onKeyDown={e => {
          if (e.key === 'Escape') { e.preventDefault(); onCancel(); }
          else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
        }} />
      {error && <p className="edit-error">{error}</p>}
      <div className="edit-actions">
        <button type="button" className="ghost-btn" onClick={onCancel} disabled={saving}>Huỷ</button>
        <button type="button" className="primary-btn" onClick={save} disabled={saving || !text.trim()}>{saving ? 'Đang lưu…' : 'Lưu'}</button>
      </div>
    </div>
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
