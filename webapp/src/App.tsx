import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, REFUSED, streamTurn, type LibraryItemMeta } from './api';
import { AmbientLine, Bubble, SystemNote, Typing } from './components/Bubbles';
import { Composer } from './components/Composer';
import { QueueBar } from './components/QueueBar';
import { IconBug, IconCamera, IconChat, IconFlask, IconGlobe, IconList, IconMap, IconPen, IconUsers } from './components/Icons';
import { MapPanel } from './components/MapPanel';
import { NewSessionSheet, SessionList, VaultGate, WorldPanel } from './components/Panels';
import { Studio } from './studio/Studio';
import { SingleChat } from './single/SingleChat';
import { NewSingleSheet } from './single/NewSingleSheet';
import { SingleProfileDrawer } from './single/SingleProfileDrawer';
import { Playground } from './playground/Playground';
import { CastDashboard } from './components/CastDashboard';
import { DOCK_QUERY, RightPane, SideDrawer, useLayout, useMedia } from './components/Sidebars';
import { SceneStrip } from './components/SceneStrip';
import { DebugPanel, sessionCost, useDebugMode } from './components/Debug';
import { XrayDrawer } from './components/Xray';
import { clearDrafts, giveBack, readDraft, setDraft, useDraftQuote, type Quote } from './drafts';
import { runTurn, stopTurn, useResumeTurn, useTurnState } from './turn';
import type { QueueView, ScriptQueue, Session, SessionMeta, VaultInfo } from './types';
import { cameraLocation, castIds, formatRp, nameOf, NARRATOR, placeName, userLocation } from './world';

type Tab = 'sessions' | 'chat' | 'map' | 'editor' | 'playground' | 'world';
const TAB_PATHS: Record<Tab, string> = {
  sessions: '/app/sessions',
  chat: '/app/chat',
  map: '/app/map',
  editor: '/app/studio',
  playground: '/app/playground',
  world: '/app/world',
};
function initialTabFromUrl(): Tab {
  const p = window.location.pathname;
  if (p.endsWith('/studio')) return 'editor';
  if (p.endsWith('/playground')) return 'playground';
  if (p.endsWith('/world')) return 'world';
  if (p.endsWith('/sessions')) return 'sessions';
  if (p.endsWith('/map')) return 'map';
  return 'chat';
}
type Note = { id: number; afterIndex: number; text: string; error?: boolean };
const SERVER_DIRECTOR = ['/skip', '/move', '/mood', '/rel', '/fact', '/mute', '/unmute', '/goto', '/checkpoint'];

/** Engine options from the saved group settings (same keys as the legacy page's collectOptions). */
function optionsFrom(S: Record<string, any>): Record<string, unknown> {
  return {
    ...S,
    provider: S.provider || 'openrouter',
    writer_route_mode: S.writer_route_mode || 'primary',
    extract_provider: S.extract_provider || 'openrouter',
    extract_reasoning: S.extract_reasoning || 'medium',
    extract_max_tokens: +S.extract_max_tokens || 3200,
    use_logic_llm: S.use_logic_llm !== false,
    embed_model: S.embed_model || 'qwen/qwen3-embedding-8b',
    rag_embedding_enabled: S.rag_embedding_enabled !== false,
    chain_max: S.chain_max === undefined ? 2 : +S.chain_max || 0,
    decision_max_rounds: Math.max(1, Math.min(3, +S.decision_max_rounds || 3)),
    decision_time_budget_s: +S.decision_time_budget_s || 4,
    memory_gate: S.memory_gate !== false,
    appraisal_escalation: S.appraisal_escalation !== false,
    atomize_memory: S.atomize_memory !== false,
    top_p: 0.95,
  };
}

export default function App() {
  const reduce = useReducedMotion();
  const [vault, setVault] = useState<VaultInfo | null>(null);
  const [tab, setTab] = useState<Tab>(initialTabFromUrl);
  const [sessions, setSessions] = useState<SessionMeta[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [options, setOptions] = useState<Record<string, unknown>>({});
  const { busy, lost, live, phase, steps, pendingUser, pendingReply, hideFrom, queue: liveQueue } = useTurnState(session?.id);
  const replyTo = useDraftQuote(session?.id || '');
  const [notes, setNotes] = useState<Note[]>([]);
  const [xray, setXray] = useState<number | null>(null);
  const [newOpen, setNewOpen] = useState(false);
  const [newSingleOpen, setNewSingleOpen] = useState(false);
  const [singleSeedCard, setSingleSeedCard] = useState<LibraryItemMeta | null>(null);
  const [studioEditId, setStudioEditId] = useState<string | null>(null);
  const [debug, setDebug] = useDebugMode();
  const [layout, setLayout] = useLayout();
  const wide = useMedia(DOCK_QUERY);
  const [drawer, setDrawer] = useState<'left' | 'right' | null>(null);
  const closeDrawer = useCallback(() => setDrawer(null), []);
  const [seenUpTo, setSeenUpTo] = useState(0); // messages before this index were there when the chat opened
  /** Set when the player rates a message 1-2 while a chain of replies is running: the chain stops there. */
  const haltChain = useRef(false);
  const sessionRef = useRef<Session | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const noteId = useRef(0);
  sessionRef.current = session;

  useEffect(() => { api.vaultStatus().then(setVault).catch(() => setVault({ open: false })); }, []);

  // Opening the vault again reloads the session, and with it a turn that was on its way.
  useEffect(() => {
    const check = () => { api.vaultStatus().then(v => { if (!v.open) { setVault(v); setSession(null); } }).catch(() => undefined); };
    window.addEventListener(REFUSED, check);
    return () => window.removeEventListener(REFUSED, check);
  }, []);

  const loadSessions = useCallback(async () => {
    const list = await api.sessions();
    setSessions(list);
    return list;
  }, []);

  const openSession = useCallback(async (id: string) => {
    const s = await api.session(id);
    setSession(s);
    setSeenUpTo(s.history.length);
    setNotes([]);
    localStorage.setItem('rplab.v4.session', id);
    setTab('chat');
  }, []);

  useEffect(() => {
    if (!vault?.open) return;
    const explicitNonChat = ['/studio', '/playground', '/world', '/sessions', '/map'].some(s => window.location.pathname.endsWith(s));
    api.settings().then(r => setOptions(optionsFrom((r.data as Record<string, any>) || {}))).catch(() => setOptions(optionsFrom({})));
    loadSessions().then(list => {
      const last = localStorage.getItem('rplab.v4.session');
      const pick = list.find(s => s.id === last) || list[0];
      if (pick) {
        api.session(pick.id).then(s => {
          setSession(s);
          setSeenUpTo(s.history.length);
          localStorage.setItem('rplab.v4.session', s.id);
          if (!explicitNonChat) setTab('chat');
        }).catch(() => { if (!explicitNonChat) setTab('sessions'); });
      } else if (!explicitNonChat) {
        setTab('sessions');
      }
    }).catch(() => undefined);
  }, [vault?.open, loadSessions]);

  useEffect(() => {
    const targetPath = TAB_PATHS[tab];
    if (targetPath && window.location.pathname.startsWith('/app') && window.location.pathname !== targetPath) {
      window.history.replaceState(null, '', targetPath);
    }
  }, [tab]);

  const renameSession = useCallback(async (id: string, title: string) => {
    const r = await api.renameSession(id, title);
    setSessions(list => list.map(s => (s.id === id ? { ...s, title: r.title } : s)));
    setSession(s => (s && s.id === id ? { ...s, title: r.title } : s));
  }, []);

  const deleteSession = useCallback(async (id: string) => {
    await api.deleteSession(id);
    setDraft(id, { text: '', quote: null, sent: null });
    if (sessionRef.current?.id === id) {
      setSession(null);
      localStorage.removeItem('rplab.v4.session');
    }
    await loadSessions();
  }, [loadSessions]);

  const created = useCallback(async (id: string) => {
    setNewOpen(false);
    setNewSingleOpen(false);
    setSingleSeedCard(null);
    await loadSessions();
    await openSession(id);
  }, [loadSessions, openSession]);

  const scrollDown = useCallback(() => {
    requestAnimationFrame(() => {
      const el = scrollRef.current;
      if (el) el.scrollTo({ top: el.scrollHeight, behavior: reduce ? 'auto' : 'smooth' });
    });
  }, [reduce]);
  useEffect(scrollDown, [session?.history.length, live?.content, lost, pendingUser, notes.length, scrollDown]);

  const addNote = (text: string, error = false) => {
    const s = sessionRef.current;
    setNotes(n => [...n, { id: ++noteId.current, afterIndex: (s?.history.length || 0) - 1, text, error }]);
  };

  const resolveChar = (token: string): string | null => {
    const fold = (x: string) => x.normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/g, 'd').toLowerCase();
    const q = fold(token.replace(/^@/, ''));
    const pack = sessionRef.current?.pack || null;
    return castIds(pack).find(id => fold(id) === q || fold(nameOf(pack, id)) === q || fold(nameOf(pack, id).split(/\s+/).pop() || '') === q) || null;
  };

  /** A turn's result, unless the player has opened another session since. */
  const showSession = useCallback((s: Session) => setSession(cur => (cur?.id === s.id ? s : cur)), []);
  useResumeTurn(session?.mode === 'single' ? null : session, showSession, text => addNote(text, true));

  type GroupTurn = { text?: string; typed?: string; quote?: Quote | null; speaker?: string | null; reason?: string; depth?: number; regenIndex?: number; note?: string };
  const playTurn = useCallback(async ({ text = '', typed, quote, speaker = null, reason, depth = 0, regenIndex, note }: GroupTurn) => {
    const s = sessionRef.current;
    if (!s) return;
    if (depth === 0) haltChain.current = false;
    const end = await runTurn({
      session: s, text, typed, quote, speaker, regenIndex, onSession: showSession,
      stream: io => streamTurn({
        ...io, session: s, options, userMsg: text, forceSpeaker: speaker, forceReason: reason, depth, regenerateIndex: regenIndex, replyTo: quote,
        director: note ? { director_note: note } : undefined,
      }),
    });
    if (!end || sessionRef.current?.id !== s.id) return;
    if (end.error) addNote(end.error, true);
    if (!end.saved || !end.session) return;
    const { info, session: fresh } = end;
    const chainMax = Number(options.chain_max) || 0;
    const nxt = info.next_speaker;
    // A "mọi người" call sets its own length (the server caps it at 7); a director script runs to its
    // end, also after one of its steps was redone.
    const canChain = depth < chainMax || (!!info.collective_all && depth < 7) || (!!info.scripted && depth < 12);
    if (nxt && haltChain.current) {
      if (info.scripted) api.scriptQueue(fresh, 'stop').then(r => { if (r.state) setSession(cur => (cur && cur.id === s.id ? { ...cur, state: r.state! } : cur)); }).catch(() => undefined);
      addNote('Đã dừng chuỗi phản ứng vì bạn không hài lòng với tin vừa rồi. Lượt sau sẽ tính tới phản hồi đó.');
    } else if ((regenIndex == null || info.scripted) && nxt && chainMax > 0 && canChain) {
      playTurn({ speaker: nxt, depth: depth + 1, reason: 'phản ứng dây chuyền: ' + (info.next_why || 'chen vào sau lượt trước') });
    }
  }, [options, showSession]);

  const send = async (text: string) => {
    const s = sessionRef.current;
    if (!s) return;
    const head = text.split(/\s+/)[0].toLowerCase();
    const arg = text.slice(head.length).trim();
    if (!text.startsWith('/')) {
      const { quote } = readDraft(s.id);
      setDraft(s.id, { quote: null });
      return playTurn({ text, quote });
    }
    // A command that did not work goes back to the box, to be corrected instead of retyped.
    const refuse = (why: string) => { giveBack(s.id, text); addNote(why, true); };
    try {
      if (SERVER_DIRECTOR.includes(head)) {
        const r = await api.director(s, text);
        setSession({ ...s, state: r.state });
        addNote(r.summary || 'Đã áp dụng.');
      } else if (head === '/say') {
        const m = arg.match(/^@?(\S+)\s*([\s\S]*)$/);
        const id = m ? resolveChar(m[1]) : null;
        if (!id) return refuse('Cú pháp: /say @Vy <hướng nói>');
        return playTurn({ typed: text, speaker: id, reason: 'đạo diễn chỉ định người nói', note: m?.[2]?.trim() || undefined });
      } else if (head === '/event') {
        if (!arg) return refuse('Cú pháp: /event <biến cố>');
        await api.event(s, cameraLocation(s.pack, s.state) || userLocation(s.state), arg);
        setSession(await api.session(s.id));
      } else {
        addNote(await api.command(s, text, options) || 'Không có kết quả.');
      }
    } catch (e) {
      refuse((e as Error).message);
    }
  };

  /** Cut the scene to a place, or bring it back to the player (the map and the label above the chat). */
  const aimCamera = async (locationId: string | null) => {
    const s = sessionRef.current;
    if (!s) return;
    try {
      const r = await api.director(s, `/goto ${locationId || ''}`.trim());
      setSession(cur => (cur && cur.id === s.id ? { ...cur, state: r.state } : cur));
      addNote(r.summary);
    } catch (e) {
      addNote((e as Error).message, true);
    }
  };

  const camera = cameraLocation(session?.pack || null, session?.state || null);
  const history = session?.history || [];
  const savedQueue = session?.state?.script_queue as ScriptQueue | undefined;
  const queueView = useMemo<QueueView | null>(() => {
    // A one-step script is an ordinary reply: no bar for it.
    if (liveQueue) return liveQueue.steps.length && !(liveQueue.steps.length === 1 && liveQueue.steps[0].index === 0) ? liveQueue : null;
    if (!savedQueue || !['running', 'paused'].includes(savedQueue.status)) return null;
    const steps = savedQueue.steps.map((st, index) => ({ index, actor: st.actor, label: st.label || st.actor })).filter(x => x.index >= savedQueue.cursor);
    return steps.length ? { id: savedQueue.id, status: savedQueue.status, active_step: busy ? steps[0].index : null, steps } : null;
  }, [liveQueue, savedQueue, busy]);
  const visible = useMemo(() => history.map((m, i) => ({ m, i })).filter(({ m, i }) => m.speaker !== 'command' && (hideFrom == null || i < hideFrom)), [history, hideFrom]);
  const lastUser = [...history].reverse().find(m => m.speaker === 'user');
  const op = (session?.pack as any)?.opening;
  const opening: string = (typeof op === 'object' && op ? op.narration : op) || '';
  const mentionNames = useMemo(() => castIds(session?.pack || null).map(id => (nameOf(session?.pack || null, id).split(/\s+/).pop() || id)), [session?.pack]);

  if (!vault) return <div className="boot" />;
  if (!vault.open) return <VaultGate onOpen={setVault} />;

  const tabs: { id: Tab; label: string; icon: React.ReactNode }[] = [
    { id: 'sessions', label: 'Phiên', icon: <IconList /> },
    { id: 'chat', label: 'Chat', icon: <IconChat /> },
    { id: 'map', label: 'Bản đồ', icon: <IconMap /> },
    { id: 'editor', label: 'Soạn', icon: <IconPen /> },
    { id: 'playground', label: 'Test', icon: <IconFlask /> },
    { id: 'world', label: 'Thế giới', icon: <IconGlobe /> },
  ];
  const leftDock = wide && layout.left;
  const rightDock = wide && layout.right;
  const worldPanel = (
    <WorldPanel debug={debug} onDebug={setDebug} onSettings={s => setOptions(optionsFrom(s))} sessionId={busy ? undefined : session?.id}
      onPack={p => setSession(s => (s ? { ...s, pack: p } : s))} vault={vault} pack={session?.pack || null} onVault={setVault}
      onLocked={() => { clearDrafts(); setVault({ open: false }); setSession(null); }} layout={layout} onLayout={setLayout} />
  );
  const mapPanel = (
    <MapPanel pack={session?.pack || null} state={session?.state || null} session={session} busy={busy}
      onState={st => setSession(cur => (cur ? { ...cur, state: st } : cur))} onCamera={aimCamera} />
  );
  const rightPane = (
    <RightPane mode={layout.rightMode} onMode={m => setLayout({ rightMode: m })} world={worldPanel}
      cast={<CastDashboard pack={session?.pack || null} state={session?.state || null} sessionId={session?.id}
        onPack={p => setSession(s => (s ? { ...s, pack: p } : s))}
        onState={st => setSession(s => (s ? { ...s, state: st } : s))} />} />
  );
  const slide = reduce ? { initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0 } }
    : { initial: { opacity: 0, x: 16 }, animate: { opacity: 1, x: 0 }, exit: { opacity: 0, x: -16 } };

  return (
    <div className="shell">
      <nav className="tabbar" aria-label="Điều hướng">
        {tabs.map(t => (
          <button key={t.id} type="button" className={tab === t.id ? 'on' : ''} onClick={() => setTab(t.id)} aria-current={tab === t.id}>
            {t.icon}<span>{t.label}</span>
            {tab === t.id && <motion.span layoutId="tab-pill" className="pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
          </button>
        ))}
      </nav>
      <main className="stage">
        <AnimatePresence mode="wait" initial={false}>
          <motion.section key={tab} className={`view view-${tab}`} {...slide} transition={{ duration: reduce ? 0.12 : 0.2 }}>
            {tab === 'sessions' && (
              <SessionList
                sessions={sessions}
                current={session?.id}
                onPick={id => openSession(id)}
                onNew={() => setNewOpen(true)}
                onNewSingle={() => { setSingleSeedCard(null); setNewSingleOpen(true); }}
                onRename={renameSession}
                onDelete={deleteSession}
              />
            )}
            {tab === 'editor' && (
              <Studio
                initialEditId={studioEditId}
                onClearInitialEdit={() => setStudioEditId(null)}
                onPlayWorld={async (pack, title) => { const r = await api.createSimulation(pack, title); await created(r.session_id); }}
                onPlaySingleCard={card => { setSingleSeedCard(card); setNewSingleOpen(true); }}
              />
            )}
            {tab === 'playground' && <Playground onGroupSettingsUpdated={s => setOptions(optionsFrom(s))} />}
            {tab === 'map' && (session?.mode === 'single' ? (
              <SingleProfileDrawer
                session={session}
                onUpdated={({ state, pack, history: h }) => setSession(cur => (cur ? {
                  ...cur,
                  state: state || cur.state,
                  pack: pack || cur.pack,
                  history: h || cur.history,
                } : cur))}
                onPromoted={worldId => { setStudioEditId(worldId); setTab('editor'); }}
              />
            ) : mapPanel)}
            {tab === 'world' && worldPanel}
            {tab === 'chat' && session?.mode === 'single' && (
              <SingleChat
                session={session}
                onSessionChange={showSession}
                debug={debug}
                onDebug={setDebug}
                onXray={tid => setXray(tid)}
                onPromotedToStudio={worldId => { setStudioEditId(worldId); setTab('editor'); }}
              />
            )}
            {tab === 'chat' && session?.mode !== 'single' && (
              <div className="chat-wrap">
              {leftDock && <aside className="dock dock-left" aria-label="Bản đồ">{mapPanel}</aside>}
              <div className="chat">
                {session ? (
                  <div className="chat-head">
                    {!leftDock && (
                      <button type="button" className="icon-btn side-btn" onClick={() => setDrawer('left')} aria-label="Mở bản đồ" title="Bản đồ"><IconMap size={18} /></button>
                    )}
                    <SceneStrip pack={session.pack} state={session.state} lastUser={lastUser} />
                    {debug && <span className="session-cost" title="Tổng chi phí phiên">${sessionCost(history).toFixed(4)}</span>}
                    <button type="button" className={`icon-btn dbg-toggle ${debug ? 'on' : ''}`} onClick={() => setDebug(!debug)}
                      aria-pressed={debug} title={debug ? 'Tắt Debug' : 'Bật Debug: model, thinking, quyết định, chi phí'} aria-label="Chế độ Debug">
                      <IconBug size={18} />
                    </button>
                    {!rightDock && (
                      <button type="button" className="icon-btn side-btn" onClick={() => setDrawer('right')}
                        aria-label={layout.rightMode === 'cast' ? 'Mở bảng nhân vật' : 'Mở khung thế giới'} title={layout.rightMode === 'cast' ? 'Nhân vật' : 'Thế giới'}>
                        {layout.rightMode === 'cast' ? <IconUsers size={18} /> : <IconGlobe size={18} />}
                      </button>
                    )}
                  </div>
                ) : null}
                {camera && (
                  <div className="camera-tag">
                    <IconCamera size={14} /> <span>Cảnh đang ở {placeName(session?.pack || null, session?.state || null, camera)}, bạn không có mặt.</span>
                    <button type="button" disabled={busy} onClick={() => aimCamera(null)}>về chỗ bạn</button>
                  </div>
                )}
                <div className="messages" ref={scrollRef}>
                  {!session && <p className="muted center">Chọn hoặc tạo một phiên ở tab Phiên.</p>}
                  {opening && <div className="opening" dangerouslySetInnerHTML={{ __html: formatRp(opening) }} />}
                  {visible.map(({ m, i }) => (
                    <div key={`${i}-${m.turn_id}`} className="msg-block">
                      <Bubble pack={session!.pack} msg={m} fresh={i >= seenUpTo} debug={debug}
                        onRegen={!busy && m.speaker !== 'user' ? () => {
                          const after = history.length - 1 - i;
                          if (after > 0 && !confirm(`Tạo lại câu này sẽ thay ${after} tin phía sau. Tiếp tục?`)) return;
                          playTurn({ speaker: m.speaker, reason: 'tạo lại (giữ người nói)', regenIndex: i });
                        } : undefined}
                        onXray={m.speaker !== 'user' && m.turn_id ? () => setXray(m.turn_id as number) : undefined}
                        onEdit={!busy && m.in_context !== false ? async content => {
                          const s = sessionRef.current;
                          if (!s) return;
                          const r = await api.editMessage(s, i, content);
                          setSession(cur => (cur && cur.id === s.id ? { ...cur, state: r.state, history: r.history } : cur));
                        } : undefined}
                        onReply={m.speaker !== 'user' && m.speaker !== NARRATOR && typeof m.turn_id === 'number' && m.in_context !== false ? () => {
                          const text = String(m.content || '').replace(/\s+/g, ' ').trim();
                          setDraft(session!.id, { quote: { turn_id: m.turn_id as number, speaker: m.speaker, excerpt: text.length > 90 ? text.slice(0, 90) + '…' : text } });
                        } : undefined}
                        reaction={typeof m.turn_id === 'number' ? session?.reactions?.[String(m.turn_id)] : undefined}
                        onReact={m.speaker !== 'user' && typeof m.turn_id === 'number' ? async level => {
                          const s = sessionRef.current;
                          if (!s) return;
                          const reactions = await api.react(s, m.turn_id as number, level);
                          if (busy && level > 0 && level <= 2) haltChain.current = true;
                          setSession(cur => (cur && cur.id === s.id ? { ...cur, reactions } : cur));
                        } : undefined}
                        deleteNote={i === history.length - 1
                          ? 'Thế giới sẽ quay về như trước tin này.'
                          : 'Phía sau còn tin khác nên thế giới giữ nguyên, chỉ mất chữ. Muốn quay lại trạng thái cũ, hãy xoá từ tin cuối lên.'}
                        onDelete={!busy ? async () => {
                          const s = sessionRef.current;
                          if (!s) return;
                          const r = await api.deleteMessage(s, i);
                          setNotes(ns => ns.filter(n => n.afterIndex !== i).map(n => (n.afterIndex > i ? { ...n, afterIndex: n.afterIndex - 1 } : n)));
                          setSession(cur => (cur && cur.id === s.id ? { ...cur, state: r.state, history: r.history } : cur));
                          if (i === s.history.length - 1 && !r.state_restored) {
                            setNotes(ns => [...ns, { id: ++noteId.current, afterIndex: r.history.length - 1,
                              text: 'Đã xoá tin, nhưng thế giới giữ nguyên: sau tin này bạn đã chỉnh thế giới trực tiếp (lệnh đạo diễn, tua giờ, sắp lại vị trí), hoặc tin quá cũ không còn bản lưu.' }]);
                          }
                        } : undefined} />
                      {m.ambient?.text && <AmbientLine text={m.ambient.text} />}
                      {notes.filter(n => n.afterIndex === i).map(n => <SystemNote key={n.id} text={n.text} error={n.error} />)}
                    </div>
                  ))}
                  {notes.filter(n => n.afterIndex < 0).map(n => <SystemNote key={n.id} text={n.text} error={n.error} />)}
                  {pendingUser && <Bubble pack={session?.pack || null} msg={{ speaker: 'user', content: pendingUser, ...(pendingReply ? { reply_to: pendingReply } : {}) }} streaming />}
                  {debug && live && !live.content && (
                    <div className="row dbg-live-row">
                      <span className="avatar avatar-ghost" />
                      <div className="bubble-wrap"><DebugPanel pack={session?.pack || null} msg={live} steps={steps} live /></div>
                    </div>
                  )}
                  {live && live.content && <Bubble pack={session?.pack || null} msg={live} streaming debug={debug} steps={steps} />}
                  <AnimatePresence>
                    {live && (!live.content || lost) && <Typing key="typing" pack={session?.pack || null} id={live.content || live.speaker === NARRATOR ? null : live.speaker} label={phase} />}
                  </AnimatePresence>
                </div>
                {queueView && (
                  <QueueBar queue={queueView} running={busy}
                    onContinue={() => {
                      const first = queueView.steps[0];
                      if (first) playTurn({ speaker: first.actor, depth: 1, reason: 'tiếp kịch bản: ' + first.label });
                    }}
                    onCancel={async () => {
                      const s = sessionRef.current;
                      if (!s) return;
                      try {
                        const r = await api.scriptQueue(s, 'cancel');
                        setSession(cur => (cur && cur.id === s.id ? { ...cur, state: r.state || cur.state } : cur));
                      } catch (e) {
                        addNote((e as Error).message, true);
                      }
                    }} />
                )}
                <Composer sessionId={session?.id || ''} busy={busy} onSend={send} onStop={() => { if (session) stopTurn(session); }}
                  quote={replyTo ? { name: nameOf(session?.pack || null, replyTo.speaker), excerpt: replyTo.excerpt } : null}
                  onClearQuote={() => { if (session) setDraft(session.id, { quote: null }); }}
                  onContinue={() => playTurn({})} mentionNames={mentionNames} />
              </div>
              {rightDock && <aside className="dock dock-right">{rightPane}</aside>}
              </div>
            )}
          </motion.section>
        </AnimatePresence>
      </main>
      <SideDrawer side="left" open={drawer === 'left' && !leftDock} onClose={closeDrawer} label="Bản đồ">{mapPanel}</SideDrawer>
      <SideDrawer side="right" open={drawer === 'right' && !rightDock} onClose={closeDrawer} label="Nhân vật và thế giới">{rightPane}</SideDrawer>
      <NewSessionSheet open={newOpen} onClose={() => setNewOpen(false)} onCreated={created} onEdit={() => { setNewOpen(false); setTab('editor'); }} />
      <NewSingleSheet
        open={newSingleOpen}
        initialCard={singleSeedCard}
        onClose={() => { setNewSingleOpen(false); setSingleSeedCard(null); }}
        onCreated={created}
      />
      <XrayDrawer sessionId={session?.id || null} turnId={xray} pack={session?.pack || null} onClose={() => setXray(null)} />
    </div>
  );
}
