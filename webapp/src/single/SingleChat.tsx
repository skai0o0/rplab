/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, ApiError, newRequestId, streamSse } from '../api';
import { Avatar, Bubble, SystemNote, Typing } from '../components/Bubbles';
import { Composer } from '../components/Composer';
import { DebugPanel, sessionCost, type PhaseStep } from '../components/Debug';
import { IconBug, IconChevron, IconClose, IconSms, IconUser, IconUsers } from '../components/Icons';
import { DOCK_QUERY, SideDrawer, useMedia } from '../components/Sidebars';
import type { Message, Pack, Session, SimState } from '../types';
import { formatClock, formatRp, nameOf, NARRATOR, placeName } from '../world';
import { SingleProfileDrawer } from './SingleProfileDrawer';

type Note = { id: number; afterIndex: number; text: string; error?: boolean };

export function SingleChat({
  session,
  onSessionChange,
  debug,
  onDebug,
  onXray,
  onPromotedToStudio,
}: {
  session: Session;
  onSessionChange: (s: Session) => void;
  debug: boolean;
  onDebug: (on: boolean) => void;
  onXray: (turnId: number) => void;
  onPromotedToStudio: (worldId: string) => void;
}) {
  const reduce = useReducedMotion();
  const wide = useMedia(DOCK_QUERY);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState<Message | null>(null);
  const [pendingUser, setPendingUser] = useState<string | null>(null);
  const [phase, setPhase] = useState('');
  const [hideFrom, setHideFrom] = useState<number | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  const [steps, setSteps] = useState<PhaseStep[]>([]);
  const [directorNote, setDirectorNote] = useState('');
  const [noteOpen, setNoteOpen] = useState(false);
  const [swipeDir, setSwipeDir] = useState(1);
  const [seenUpTo, setSeenUpTo] = useState(session.history.length);

  const sessionRef = useRef(session);
  sessionRef.current = session;
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const noteId = useRef(0);

  useEffect(() => {
    setSeenUpTo(session.history.length);
    setNotes([]);
    setHideFrom(null);
  }, [session.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const scrollDown = useCallback(() => {
    requestAnimationFrame(() => {
      const el = scrollRef.current;
      if (el) el.scrollTo({ top: el.scrollHeight, behavior: reduce ? 'auto' : 'smooth' });
    });
  }, [reduce]);
  useEffect(scrollDown, [session.history.length, live?.content, pendingUser, notes.length, scrollDown]);

  const addNote = (text: string, error = false) => {
    setNotes(n => [...n, { id: ++noteId.current, afterIndex: sessionRef.current.history.length - 1, text, error }]);
  };

  const cid = session.pack.cast?.[0]?.char_id || '';
  const cname = nameOf(session.pack, cid);
  const chType = ((session.state as any).active_channel?.channel_type || 'in_person') as 'in_person' | 'dm_text';
  const engineMode = ((session.state as any).single_engine_mode || 'sim_lite') as 'sim_lite' | 'direct';

  const runTurn = async (userMsg: string, regenIndex: number | null = null) => {
    const s = sessionRef.current;
    setBusy(true);
    if (regenIndex != null) setHideFrom(regenIndex);
    if (userMsg) setPendingUser(userMsg);
    const msg: Message = { speaker: cid || NARRATOR, content: '' };
    setLive({ ...msg });
    setSteps([{ label: 'Gửi lượt 1-1', at: performance.now() }]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    let committed = false;
    let error = '';
    try {
      await streamSse(
        `/v4/single/${encodeURIComponent(s.id)}/turn`,
        {
          request_id: newRequestId(),
          user_msg: userMsg,
          channel_override: chType,
          engine_mode: engineMode,
          ...(regenIndex != null ? { regenerate_index: regenIndex } : {}),
          ...(directorNote.trim() ? { director_note: directorNote.trim() } : {}),
        },
        ev => {
          if (ev.type === 'phase') {
            setPhase(ev.label || '');
            if (ev.label) setSteps(st => [...st, { label: ev.label, at: performance.now() }]);
          } else if (ev.type === 'director') {
            msg.speaker = ev.speaker || msg.speaker;
            msg.director = ev;
            setLive({ ...msg });
          } else if (ev.type === 'reasoning') {
            if (!msg.reasoning) setPhase('Đang viết…');
            msg.reasoning = String(msg.reasoning || '') + (ev.text || '');
            setLive({ ...msg });
          } else if (['usage', 'writer_route', 'lore'].includes(ev.type)) {
            (msg as Record<string, unknown>)[ev.type] = ev;
            setLive({ ...msg });
          } else if (ev.type === 'content') {
            msg.content += ev.text || '';
            setLive({ ...msg });
          } else if (ev.type === 'reset_content') {
            msg.content = '';
            setLive({ ...msg });
          } else if (ev.type === 'commit') {
            committed = true;
          } else if (ev.type === 'error') {
            error = ev.text || 'Lượt chưa hoàn tất.';
          } else if (ev.type === 'notice' && ev.text) {
            setPhase(ev.text);
          }
        },
        { signal: ctrl.signal },
      );
    } catch (e) {
      error = ctrl.signal.aborted ? 'Đã dừng.' : ((e as ApiError).message || 'Lỗi kết nối.');
    }
    abortRef.current = null;
    setPhase('');
    setLive(null);
    setPendingUser(null);
    setHideFrom(null);
    setBusy(false);

    if (committed && !error) {
      const fresh = await api.session(s.id).catch(() => null);
      if (fresh) onSessionChange(fresh);
      if (directorNote.trim()) setDirectorNote('');
    } else {
      addNote(error || 'Lượt chưa hoàn tất.', true);
    }
  };

  const toggleConfig = async (patch: Record<string, unknown>) => {
    if (busy) return;
    try {
      const r = await api.singleConfig(session.id, patch);
      onSessionChange({ ...session, state: r.state, pack: r.pack });
    } catch (e) {
      addNote((e as Error).message, true);
    }
  };

  const swipeGreeting = async (delta: number) => {
    const sm = (session.pack as any).single_meta;
    const list: string[] = sm?.greetings || [];
    if (!list.length || session.history.length > 0) return;
    setSwipeDir(delta >= 0 ? 1 : -1);
    const next = (Number(sm.greeting_idx || 0) + delta + list.length) % list.length;
    try {
      const r = await api.singleGreeting(session.id, { greeting_idx: next });
      onSessionChange(r.session);
    } catch (e) {
      addNote((e as Error).message, true);
    }
  };

  const history = session.history || [];
  const visible = useMemo(
    () => history.map((m, i) => ({ m, i })).filter(({ m, i }) => m.speaker !== 'command' && (hideFrom == null || i < hideFrom)),
    [history, hideFrom],
  );
  const op = (session.pack as any).opening;
  const opening: string = (typeof op === 'object' && op ? op.narration : op) || '';
  const greetings: string[] = ((session.pack as any).single_meta?.greetings || []) as string[];
  const greetingIdx = Number((session.pack as any).single_meta?.greeting_idx || 0);
  const ent = session.state.entities?.[cid];

  const profileNode = (
    <SingleProfileDrawer
      session={session}
      onUpdated={({ state, pack, history: h }) => onSessionChange({
        ...session,
        state: (state as SimState) || session.state,
        pack: (pack as Pack) || session.pack,
        history: h || session.history,
      })}
      onPromoted={onPromotedToStudio}
    />
  );

  const placeLabel = placeName(session.pack, session.state, ent?.location_id);
  const clockLabel = formatClock(session.state.clock);

  return (
    <div className="chat-wrap">
      <div className="chat">
        <div className="chat-head sg-head">
          <div className="sg-head-who">
            <Avatar pack={session.pack} id={cid} size={34} />
            <div className="sg-head-meta">
              <strong>{cname}</strong>
              <span className="muted">
                <span className={`status-dot ${chType === 'dm_text' ? 'idle' : 'saved'}`} aria-hidden />
                <AnimatePresence mode="popLayout" initial={false}>
                  <motion.span
                    key={placeLabel}
                    initial={reduce ? { opacity: 0 } : { opacity: 0, x: 6 }}
                    animate={{ opacity: 1, x: 0 }}
                    exit={reduce ? { opacity: 0 } : { opacity: 0, x: -6 }}
                    transition={{ duration: 0.18 }}
                  >
                    {placeLabel}
                  </motion.span>
                </AnimatePresence>
                <span>·</span>
                <AnimatePresence mode="popLayout" initial={false}>
                  <motion.span
                    key={clockLabel}
                    initial={reduce ? { opacity: 0 } : { y: -8, opacity: 0 }}
                    animate={{ y: 0, opacity: 1 }}
                    exit={reduce ? { opacity: 0 } : { y: 8, opacity: 0 }}
                    transition={{ duration: 0.18 }}
                  >
                    {clockLabel}
                  </motion.span>
                </AnimatePresence>
                {ent?.mood && ent.mood !== 'normal' ? ` · ${ent.mood}` : ''}
              </span>
            </div>
          </div>

          <div className="sg-head-tools">
            <button
              type="button"
              className={`sg-pill ${chType === 'dm_text' ? 'on' : ''}`}
              disabled={busy}
              title="Chuyển Gặp mặt / Nhắn tin"
              onClick={() => toggleConfig({ channel_type: chType === 'dm_text' ? 'in_person' : 'dm_text' })}
            >
              {chType === 'dm_text' ? <><IconSms size={14} /> Nhắn tin</> : <><IconUsers size={14} /> Gặp mặt</>}
            </button>
            <button
              type="button"
              className={`sg-pill ${engineMode === 'direct' ? 'on' : ''}`}
              disabled={busy}
              title="Chuyển Sim-lite (Logic) / Direct (Nhanh)"
              onClick={() => toggleConfig({ engine_mode: engineMode === 'sim_lite' ? 'direct' : 'sim_lite' })}
            >
              {engineMode === 'sim_lite' ? 'Sim-lite' : 'Direct'}
            </button>
            {debug && <span className="session-cost">${sessionCost(history).toFixed(4)}</span>}
            <button type="button" className={`icon-btn dbg-toggle ${debug ? 'on' : ''}`} onClick={() => onDebug(!debug)} aria-pressed={debug} aria-label="Debug">
              <IconBug size={18} />
            </button>
            {!wide && (
              <button type="button" className="icon-btn side-btn" onClick={() => setDrawerOpen(true)} aria-label="Hồ sơ nhân vật">
                <IconUser size={18} />
              </button>
            )}
          </div>
        </div>

        <div className="messages" ref={scrollRef}>
          {opening && (
            <div className="opening sg-opening">
              <AnimatePresence mode="wait" initial={false}>
                <motion.div
                  key={`${greetingIdx}-${opening.slice(0, 24)}`}
                  initial={reduce ? { opacity: 0 } : { opacity: 0, x: swipeDir * 14 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={reduce ? { opacity: 0 } : { opacity: 0, x: -swipeDir * 14 }}
                  transition={{ duration: reduce ? 0.1 : 0.18, ease: [0.2, 0.8, 0.2, 1] }}
                  dangerouslySetInnerHTML={{ __html: formatRp(opening) }}
                />
              </AnimatePresence>
              {history.length === 0 && greetings.length > 1 && (
                <div className="sg-greet-bar">
                  <button type="button" onClick={() => swipeGreeting(-1)} aria-label="Lời mở đầu trước">
                    <span style={{ display: 'inline-flex', transform: 'rotate(180deg)' }}><IconChevron size={14} /></span>
                  </button>
                  <span className="muted" style={{ fontVariantNumeric: 'tabular-nums' }}>Mở đầu {greetingIdx + 1} / {greetings.length}</span>
                  <button type="button" onClick={() => swipeGreeting(1)} aria-label="Lời mở đầu sau">
                    <IconChevron size={14} />
                  </button>
                </div>
              )}
            </div>
          )}

          {visible.map(({ m, i }) => (
            <div key={`${i}-${m.turn_id}`} className="msg-block">
              <Bubble
                pack={session.pack}
                msg={m}
                fresh={i >= seenUpTo}
                debug={debug}
                onRegen={!busy && m.speaker !== 'user' ? () => {
                  const after = history.length - 1 - i;
                  if (after > 0 && !confirm(`Tạo lại câu này sẽ thay ${after} tin phía sau. Tiếp tục?`)) return;
                  runTurn('', i);
                } : undefined}
                onXray={m.speaker !== 'user' && m.turn_id ? () => onXray(m.turn_id as number) : undefined}
                onEdit={!busy && m.in_context !== false ? async content => {
                  const r = await api.editMessage(session, i, content);
                  onSessionChange({ ...session, state: r.state, history: r.history });
                } : undefined}
                reaction={typeof m.turn_id === 'number' ? session.reactions?.[String(m.turn_id)] : undefined}
                onReact={m.speaker !== 'user' && typeof m.turn_id === 'number' ? async level => {
                  const reactions = await api.react(session, m.turn_id as number, level);
                  onSessionChange({ ...session, reactions });
                } : undefined}
                deleteNote={i === history.length - 1 ? 'Trạng thái 1-1 sẽ quay về trước tin này.' : 'Phía sau còn tin khác nên trạng thái giữ nguyên.'}
                onDelete={!busy ? async () => {
                  const r = await api.deleteMessage(session, i);
                  onSessionChange({ ...session, state: r.state, history: r.history });
                } : undefined}
              />
              {notes.filter(n => n.afterIndex === i).map(n => <SystemNote key={n.id} text={n.text} error={n.error} />)}
            </div>
          ))}
          {notes.filter(n => n.afterIndex < 0).map(n => <SystemNote key={n.id} text={n.text} error={n.error} />)}
          {pendingUser && <Bubble pack={session.pack} msg={{ speaker: 'user', content: pendingUser }} streaming />}
          <AnimatePresence>
            {live && !live.content && <Typing key="typing" pack={session.pack} id={cid || null} label={phase} />}
          </AnimatePresence>
          {debug && live && !live.content && (
            <div className="row dbg-live-row">
              <span className="avatar avatar-ghost" />
              <div className="bubble-wrap"><DebugPanel pack={session.pack} msg={live} steps={steps} live /></div>
            </div>
          )}
          {live && live.content && <Bubble pack={session.pack} msg={live} streaming debug={debug} steps={steps} />}
        </div>

        <div className="sg-ooc-wrap">
          <button type="button" className="ed-link" onClick={() => setNoteOpen(v => !v)}>
            {noteOpen ? 'Ẩn gợi ý diễn xuất' : (directorNote.trim() ? 'Đang có gợi ý diễn xuất' : '+ Gợi ý diễn xuất (OOC)')}
          </button>
          <AnimatePresence initial={false}>
            {noteOpen && (
              <motion.div
                className="sg-ooc-chip"
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: 4 }}
                transition={{ duration: 0.15 }}
              >
                <input
                  className="sg-ooc-input"
                  value={directorNote}
                  onChange={e => setDirectorNote(e.target.value)}
                  placeholder="Gợi ý cho lượt tới (vd: trả lời ngập ngừng hơn, nhớ chuyện hôm qua…)"
                />
                {directorNote && (
                  <button type="button" className="icon-btn" style={{ width: 26, height: 26 }} onClick={() => setDirectorNote('')} aria-label="Xóa gợi ý">
                    <IconClose size={13} />
                  </button>
                )}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <Composer
          busy={busy}
          onSend={t => runTurn(t)}
          onStop={() => abortRef.current?.abort()}
          onContinue={() => runTurn('')}
          mentionNames={[cname]}
        />
      </div>

      {wide && <aside className="dock dock-right" aria-label="Hồ sơ 1-1">{profileNode}</aside>}
      <SideDrawer side="right" open={drawerOpen && !wide} onClose={() => setDrawerOpen(false)} label="Hồ sơ 1-1">
        {profileNode}
      </SideDrawer>
    </div>
  );
}
