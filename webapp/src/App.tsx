import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, ApiError, newRequestId, streamTurn, type LibraryItemMeta } from './api';
import { AmbientLine, Bubble, SystemNote, Typing } from './components/Bubbles';
import { Composer } from './components/Composer';
import { QueueBar } from './components/QueueBar';
import { IconBug, IconChat, IconFlask, IconGlobe, IconList, IconMap, IconPen, IconUsers } from './components/Icons';
import { MapTree, NewSessionSheet, SessionList, VaultGate, WorldPanel } from './components/Panels';
import { Studio } from './studio/Studio';
import { SingleChat } from './single/SingleChat';
import { NewSingleSheet } from './single/NewSingleSheet';
import { SingleProfileDrawer } from './single/SingleProfileDrawer';
import { Playground } from './playground/Playground';
import { CastDashboard } from './components/CastDashboard';
import { DOCK_QUERY, RightPane, SideDrawer, useLayout, useMedia } from './components/Sidebars';
import { SceneStrip } from './components/SceneStrip';
import { DebugPanel, sessionCost, useDebugMode, type PhaseStep } from './components/Debug';
import { XrayDrawer } from './components/Xray';
import type { Message, QueueView, ScriptQueue, Session, SessionMeta, StreamEvent, VaultInfo } from './types';
import { castIds, formatRp, locations, nameOf, NARRATOR } from './world';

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
const SERVER_DIRECTOR = ['/skip', '/move', '/mood', '/rel', '/fact', '/mute', '/unmute', '/checkpoint'];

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

/** No byte for this long, heartbeats included, means the stream is dead. */
const STREAM_DEAD_MS = 35_000;
/** After the app comes back to the foreground, a live stream delivers a heartbeat within this time. */
const RESUME_GRACE_MS = 12_000;

/** Poll the saved session until the turn that lost its stream shows up (about 4 minutes at most). */
async function waitForSavedTurn(start: Session, regen: boolean): Promise<Session | null> {
  const rev = start.state.simulation_revision || 0;
  for (let i = 0; i < 80; i++) {
    const fresh = await api.session(start.id).catch(() => null);
    if (fresh && (fresh.state.simulation_revision || 0) > rev && (regen || fresh.history.length > start.history.length)) return fresh;
    await new Promise(r => setTimeout(r, 3000));
  }
  return null;
}

export default function App() {
  const reduce = useReducedMotion();
  const [vault, setVault] = useState<VaultInfo | null>(null);
  const [tab, setTab] = useState<Tab>(initialTabFromUrl);
  const [sessions, setSessions] = useState<SessionMeta[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [options, setOptions] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState<Message | null>(null);
  const [pendingUser, setPendingUser] = useState<string | null>(null);
  const [phase, setPhase] = useState('');
  const [hideFrom, setHideFrom] = useState<number | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  const [camera, setCamera] = useState<string | null>(null);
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
  const [steps, setSteps] = useState<PhaseStep[]>([]);
  const [seenUpTo, setSeenUpTo] = useState(0); // messages before this index were there when the chat opened
  const abortRef = useRef<AbortController | null>(null);
  /** The running turn's request id, and the stop request sent for it (the stream waits for it). */
  const requestRef = useRef<string | null>(null);
  const stopRef = useRef<Promise<unknown> | null>(null);
  /** The director's queue as the running turn reports it (``queue_state``); else the saved one is shown. */
  const [liveQueue, setLiveQueue] = useState<QueueView | null>(null);
  type Quote = { turn_id: number; speaker: string; excerpt: string };
  const [replyTo, setReplyTo] = useState<Quote | null>(null);
  const [pendingReply, setPendingReply] = useState<Quote | null>(null);
  /** Set when the player rates a message 1-2 while a chain of replies is running: the chain stops there. */
  const haltChain = useRef(false);
  const sessionRef = useRef<Session | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const noteId = useRef(0);
  sessionRef.current = session;

  useEffect(() => { api.vaultStatus().then(setVault).catch(() => setVault({ open: false })); }, []);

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
    setHideFrom(null);
    setCamera(null);
    setReplyTo(null);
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
  useEffect(scrollDown, [session?.history.length, live?.content, pendingUser, notes.length, scrollDown]);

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

  const runTurn = useCallback(async (userMsg: string, forceSpeaker: string | null, depth: number, reason: string | null, regenIndex: number | null = null, note?: string, quote?: Quote | null) => {
    const s = sessionRef.current;
    if (!s) return;
    if (depth === 0) haltChain.current = false;
    setBusy(true);
    setPendingReply(userMsg && quote ? quote : null);
    if (regenIndex != null) setHideFrom(regenIndex); // hide the replaced messages at once
    if (userMsg) setPendingUser(userMsg);
    const msg: Message = { speaker: forceSpeaker || NARRATOR, content: '' };
    setLive({ ...msg });
    setSteps([{ label: 'Gửi lượt', at: performance.now() }]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const requestId = newRequestId();
    requestRef.current = requestId;
    stopRef.current = null;
    let committed: StreamEvent | null = null;
    let error = '';
    // The server keeps running a turn after the connection drops (iOS suspends a backgrounded web
    // app and its stream never resumes). Detect a dead stream, then wait for the saved turn instead.
    let lastByte = Date.now();
    let shownAt = document.visibilityState === 'visible' ? Date.now() : 0;
    let lost = false;
    const onVisible = () => { if (document.visibilityState === 'visible') shownAt = Date.now(); };
    document.addEventListener('visibilitychange', onVisible);
    const watchdog = window.setInterval(() => {
      const now = Date.now();
      const silent = now - lastByte > STREAM_DEAD_MS;
      const notResumed = shownAt > 0 && lastByte < shownAt && now - shownAt > RESUME_GRACE_MS;
      if (document.visibilityState === 'visible' && (silent || notResumed)) { lost = true; ctrl.abort(); }
    }, 1000);
    try {
      await streamTurn({
        session: s, options, userMsg, forceSpeaker, forceReason: reason, depth, regenerateIndex: regenIndex, signal: ctrl.signal, requestId,
        replyTo: quote || null,
        onActivity: () => { lastByte = Date.now(); },
        director: { ...(camera ? { camera_location: camera } : {}), ...(note ? { director_note: note } : {}) },
      }, ev => {
        if (ev.type === 'phase') {
          setPhase(ev.label || '');
          if (ev.label) setSteps(st => [...st, { label: ev.label, at: performance.now() }]);
        }
        else if (ev.type === 'director') {
          msg.speaker = ev.speaker || msg.speaker;
          msg.director = ev;
          setSteps(st => [...st, { label: `Đạo diễn chọn ${nameOf(s.pack, ev.speaker)}`, at: performance.now() }]);
          setLive({ ...msg });
        }
        else if (ev.type === 'reasoning') {
          if (!msg.reasoning) setPhase('Đang viết…');
          msg.reasoning = String(msg.reasoning || '') + (ev.text || '');
          setLive({ ...msg });
        }
        else if (['usage', 'writer_route', 'xray', 'lore'].includes(ev.type)) {
          (msg as Record<string, unknown>)[ev.type] = ev;
          setLive({ ...msg });
        }
        else if (ev.type === 'content') { msg.content += ev.text || ''; setLive({ ...msg }); }
        else if (ev.type === 'reset_content') { msg.content = ''; setLive({ ...msg }); }
        else if (ev.type === 'commit') committed = ev;
        else if (ev.type === 'queue_state') setLiveQueue(ev as unknown as QueueView);
        else if (ev.type === 'error') error = ev.text || 'Lượt chưa hoàn tất.';
        else if (ev.type === 'notice' && ev.text) setPhase(ev.text);
      });
    } catch (e) {
      const dropped = lost || (!ctrl.signal.aborted && !(e instanceof ApiError));
      error = dropped ? '' : ctrl.signal.aborted ? 'Đã dừng.' : (e as Error).message;
      lost = dropped;
    }
    window.clearInterval(watchdog);
    document.removeEventListener('visibilitychange', onVisible);
    requestRef.current = null;
    setLiveQueue(null);
    if (!committed && !error && lost) {
      abortRef.current = null;
      setPhase('Mất kết nối, đang lấy lượt đã lưu…');
      const saved = await waitForSavedTurn(s, regenIndex != null);
      setPhase('');
      setLive(null);
      setPendingUser(null);
      setHideFrom(null);
      setBusy(false);
      if (saved) setSession(saved);
      else addNote('Mất kết nối với máy chủ và chưa thấy lượt được lưu. Lượt có thể vẫn đang chạy: tải lại phiên sau ít phút.', true);
      return;
    }
    abortRef.current = null;
    setPhase('');
    if (committed && !error) {
      const fresh = await api.session(s.id).catch(() => null);
      setLive(null);
      setPendingUser(null);
      setHideFrom(null);
      if (fresh) setSession(fresh);
      setBusy(false);
      const info = (committed as StreamEvent).info || {};
      const chainMax = Number(options.chain_max) || 0;
      const nxt = info.next_speaker;
      // A "mọi người" call sets its own length (the server caps it at 7); a director script runs to its
      // end, also after one of its steps was redone.
      const canChain = depth < chainMax || (!!info.collective_all && depth < 7) || (!!info.scripted && depth < 12);
      if (nxt && haltChain.current) {
        if (info.scripted) api.scriptQueue(fresh || s, 'stop').then(r => { if (r.state) setSession(cur => (cur && cur.id === s.id ? { ...cur, state: r.state! } : cur)); }).catch(() => undefined);
        addNote('Đã dừng chuỗi phản ứng vì bạn không hài lòng với tin vừa rồi. Lượt sau sẽ tính tới phản hồi đó.');
      } else if ((regenIndex == null || info.scripted) && nxt && chainMax > 0 && canChain && fresh) {
        sessionRef.current = fresh;
        runTurn('', nxt, depth + 1, 'phản ứng dây chuyền: ' + (info.next_why || 'chen vào sau lượt trước'));
      }
      return;
    }
    // failed or stopped: bring the old messages back and say why
    if (stopRef.current) {
      // Stopped by the player: nothing of this step was saved; the script now waits at this step.
      await stopRef.current;
      const fresh = await api.session(s.id).catch(() => null);
      if (fresh) setSession(fresh);
    }
    setLive(null);
    setPendingUser(null);
    setHideFrom(null);
    setBusy(false);
    addNote(error || 'Lượt chưa hoàn tất.', true);
  }, [options, camera]);

  const send = async (text: string) => {
    const s = sessionRef.current;
    if (!s) return;
    const head = text.split(/\s+/)[0].toLowerCase();
    const arg = text.slice(head.length).trim();
    if (!text.startsWith('/')) {
      const q = replyTo;
      setReplyTo(null);
      return runTurn(text, null, 0, null, null, undefined, q);
    }
    try {
      if (SERVER_DIRECTOR.includes(head)) {
        const r = await api.director(s, text);
        setSession({ ...s, state: r.state });
        addNote(r.summary || 'Đã áp dụng.');
      } else if (head === '/say') {
        const m = arg.match(/^@?(\S+)\s*([\s\S]*)$/);
        const id = m ? resolveChar(m[1]) : null;
        if (!id) return addNote('Cú pháp: /say @Vy <hướng nói>', true);
        return runTurn('', id, 0, 'đạo diễn chỉ định người nói', null, m?.[2]?.trim() || undefined);
      } else if (head === '/goto') {
        if (!arg) { setCamera(null); return addNote('Camera theo bạn.'); }
        const fold = (x: string) => x.normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/g, 'd').toLowerCase();
        const locs = locations(s.pack, s.state);
        const hit = Object.entries(locs).find(([id, n]) => fold(id) === fold(arg).replace(/\s+/g, '_') || fold(n.name || '').includes(fold(arg)));
        if (!hit) return addNote(`Không tìm thấy địa điểm "${arg}".`, true);
        setCamera(hit[0]);
        addNote(`Camera: ${hit[1].name || hit[0]}. Lượt tới diễn ở đó.`);
      } else if (head === '/event') {
        if (!arg) return addNote('Cú pháp: /event <biến cố>', true);
        await api.event(s, camera || s.state.entities?.user?.location_id || null, arg);
        setSession(await api.session(s.id));
      } else {
        addNote(await api.command(s, text, options) || 'Không có kết quả.');
      }
    } catch (e) {
      addNote((e as Error).message, true);
    }
  };

  const stopTurn = () => {
    const s = sessionRef.current;
    const rid = requestRef.current;
    if (s && rid && !stopRef.current) stopRef.current = api.scriptQueue(s, 'stop', rid).catch(() => null);
    abortRef.current?.abort();
  };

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
      onLocked={() => { setVault({ open: false }); setSession(null); }} layout={layout} onLayout={setLayout} />
  );
  const mapPanel = (
    <MapTree pack={session?.pack || null} state={session?.state || null} session={session} busy={busy}
      onState={st => setSession(cur => (cur ? { ...cur, state: st } : cur))} />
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
                onSessionChange={setSession}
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
                {camera && <div className="camera-tag">Camera: {locations(session?.pack || null, session?.state || null)[camera]?.name || camera} <button type="button" onClick={() => setCamera(null)}>về chỗ bạn</button></div>}
                <div className="messages" ref={scrollRef}>
                  {!session && <p className="muted center">Chọn hoặc tạo một phiên ở tab Phiên.</p>}
                  {opening && <div className="opening" dangerouslySetInnerHTML={{ __html: formatRp(opening) }} />}
                  {visible.map(({ m, i }) => (
                    <div key={`${i}-${m.turn_id}`} className="msg-block">
                      <Bubble pack={session!.pack} msg={m} fresh={i >= seenUpTo} debug={debug}
                        onRegen={!busy && m.speaker !== 'user' ? () => {
                          const after = history.length - 1 - i;
                          if (after > 0 && !confirm(`Tạo lại câu này sẽ thay ${after} tin phía sau. Tiếp tục?`)) return;
                          runTurn('', m.speaker, 0, 'tạo lại (giữ người nói)', i);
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
                          setReplyTo({ turn_id: m.turn_id as number, speaker: m.speaker, excerpt: text.length > 90 ? text.slice(0, 90) + '…' : text });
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
                  <AnimatePresence>
                    {live && !live.content && <Typing key="typing" pack={session?.pack || null} id={live.speaker === NARRATOR ? null : live.speaker} label={phase} />}
                  </AnimatePresence>
                  {debug && live && !live.content && (
                    <div className="row dbg-live-row">
                      <span className="avatar avatar-ghost" />
                      <div className="bubble-wrap"><DebugPanel pack={session?.pack || null} msg={live} steps={steps} live /></div>
                    </div>
                  )}
                  {live && live.content && <Bubble pack={session?.pack || null} msg={live} streaming debug={debug} steps={steps} />}
                </div>
                {queueView && (
                  <QueueBar queue={queueView} running={busy}
                    onContinue={() => {
                      const first = queueView.steps[0];
                      if (sessionRef.current && first) runTurn('', first.actor, 1, 'tiếp kịch bản: ' + first.label);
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
                <Composer busy={busy} onSend={send} onStop={stopTurn}
                  quote={replyTo ? { name: nameOf(session?.pack || null, replyTo.speaker), excerpt: replyTo.excerpt } : null}
                  onClearQuote={() => setReplyTo(null)}
                  onContinue={() => { if (sessionRef.current) runTurn('', null, 0, null); }} mentionNames={mentionNames} />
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
