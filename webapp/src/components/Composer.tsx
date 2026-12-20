import { AnimatePresence, motion } from 'motion/react';
import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { setDraft, useDraftText } from '../drafts';
import { IconClose, IconContinue, IconReply, IconSend, IconStop } from './Icons';

export const COMMANDS: { cmd: string; desc: string }[] = [
  { cmd: '/say @', desc: 'NPC nói tiếp, kèm hướng' },
  { cmd: '/goto ', desc: 'Cắt cảnh sang một nơi hoặc @người (trống = về chỗ bạn)' },
  { cmd: '/skip ', desc: 'Tua giờ: 2 tiếng, tối nay, sáng mai' },
  { cmd: '/move @', desc: 'Kéo nhân vật sang nơi khác' },
  { cmd: '/mood @', desc: 'Đổi tâm trạng' },
  { cmd: '/rel @', desc: 'Sửa quan hệ level/trust/friction' },
  { cmd: '/fact ', desc: 'Ký ức chỉ người được gắn @ biết' },
  { cmd: '/mute @', desc: 'NPC im lặng (vẫn nghe)' },
  { cmd: '/unmute @', desc: 'Cho NPC nói lại' },
  { cmd: '/event ', desc: 'Biến cố tại nơi camera đứng' },
  { cmd: '/checkpoint ', desc: 'Lưu điểm để tua lại' },
  { cmd: '/state', desc: 'Soi trạng thái cả phòng' },
  { cmd: '/mind @', desc: 'Độc thoại nội tâm' },
  { cmd: '/mem @', desc: 'Bộ nhớ & người chứng kiến' },
  { cmd: '/ooc ', desc: 'Hỏi Game Master' },
  { cmd: '/help', desc: 'Hướng dẫn lệnh' },
];

type Props = {
  /** The text in the box belongs to this session and survives leaving the chat. */
  sessionId: string;
  busy: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  /** Send nothing and let the characters carry the scene on. */
  onContinue: () => void;
  mentionNames: string[];
  /** The character message being answered (Trả lời): shown above the box until sent or cleared. */
  quote?: { name: string; excerpt: string } | null;
  onClearQuote?: () => void;
};

export function Composer({ sessionId, busy, onSend, onStop, onContinue, mentionNames, quote, onClearQuote }: Props) {
  const text = useDraftText(sessionId);
  const setText = (t: string) => setDraft(sessionId, { text: t });
  const [active, setActive] = useState(0);
  const ref = useRef<HTMLTextAreaElement>(null);

  const suggestions = useMemo(() => {
    if (!text.startsWith('/')) return [];
    const head = text.split(/\s/)[0].toLowerCase();
    const atMatch = text.match(/@([^\s]*)$/);
    if (atMatch && text.includes(' ')) {
      const q = atMatch[1].toLowerCase();
      return mentionNames.filter(n => n.toLowerCase().startsWith(q)).slice(0, 6)
        .map(n => ({ cmd: text.slice(0, text.length - atMatch[1].length) + n + ' ', desc: '' }));
    }
    if (text.includes(' ')) return [];
    return COMMANDS.filter(c => c.cmd.trim().startsWith(head)).slice(0, 8);
  }, [text, mentionNames]);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    const borders = el.offsetHeight - el.clientHeight; // not part of scrollHeight
    el.style.height = Math.min(el.scrollHeight + borders, 180) + 'px';
  }, [text]);
  const pick = (v: string) => { setText(v); setActive(0); requestAnimationFrame(() => ref.current?.focus()); };
  const submit = () => {
    const t = text.trim();
    if (!t || busy) return;
    setText('');
    onSend(t);
  };

  return (
    <div className={`composer ${quote ? 'quoting' : ''}`}>
      {quote && (
        <div className="quote-chip">
          <IconReply size={14} />
          <span>Trả lời <b>{quote.name}</b>: {quote.excerpt}</span>
          <button type="button" onClick={onClearQuote} aria-label="Bỏ trích dẫn" title="Bỏ trích dẫn"><IconClose size={14} /></button>
        </div>
      )}
      <AnimatePresence>
        {suggestions.length > 0 && (
          <motion.ul className="suggest" role="listbox" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 6 }} transition={{ duration: 0.15 }}>
            {suggestions.map((s, i) => (
              <li key={s.cmd} role="option" aria-selected={i === active} className={i === active ? 'on' : ''}
                onMouseDown={e => { e.preventDefault(); pick(s.cmd); }}>
                <code>{s.cmd.trim()}</code>{s.desc && <span>{s.desc}</span>}
              </li>
            ))}
          </motion.ul>
        )}
      </AnimatePresence>
      <textarea
        ref={ref}
        rows={1}
        value={text}
        placeholder="Nhắn tin, gõ / để ra lệnh, hoặc để trống rồi bấm Tiếp diễn"
        onChange={e => { setText(e.target.value); setActive(0); }}
        onKeyDown={e => {
          if (suggestions.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
            e.preventDefault();
            setActive(a => (a + (e.key === 'ArrowDown' ? 1 : suggestions.length - 1)) % suggestions.length);
          } else if (suggestions.length && e.key === 'Tab') {
            e.preventDefault();
            pick(suggestions[active].cmd);
          } else if (e.key === 'Escape' && quote) {
            onClearQuote?.();
          } else if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!text.trim()) { if (!busy && !quote) onContinue(); return; }
            if (suggestions.length && text.trim() !== suggestions[active].cmd.trim() && !text.includes(' ')) pick(suggestions[active].cmd);
            else submit();
          }
        }}
      />
      {busy ? (
        <button type="button" className="send stop" onClick={onStop} aria-label="Dừng"><IconStop /></button>
      ) : text.trim() ? (
        <button type="button" className="send" onClick={submit} aria-label="Gửi"><IconSend /></button>
      ) : (
        <button type="button" className="send cont" onClick={onContinue} title="Không nói gì, để các nhân vật tiếp diễn" aria-label="Tiếp diễn"><IconContinue /></button>
      )}
    </div>
  );
}
