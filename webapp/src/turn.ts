import { useEffect, useRef, useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';
import { api, ApiError, newRequestId } from './api';
import type { PhaseStep } from './components/Debug';
import { giveBack, readDraft, setDraft, type Quote } from './drafts';
import type { Message, QueueView, Session, StreamEvent } from './types';
import { nameOf, NARRATOR } from './world';

/**
 * One running turn per session, shared by the group and the 1-1 chat.
 *
 * The server keeps running a turn after its connection drops (a phone suspends a backgrounded web app
 * and the stream never resumes). So a turn that ends without a commit is never guessed at: the server
 * is asked by request id how it ended. State lives outside React, so leaving the tab keeps the turn.
 */

export type TurnState = {
  busy: boolean;
  /** The stream is gone and the server is being asked how the turn ended (``phase`` says so). */
  lost: boolean;
  phase: string;
  steps: PhaseStep[];
  live: Message | null;
  pendingUser: string | null;
  pendingReply: Quote | null;
  /** Messages from this index on are being replaced by a regenerated one. */
  hideFrom: number | null;
  /** The director's queue as the running turn reports it. */
  queue: QueueView | null;
};
export type TurnIo = { requestId: string; signal: AbortSignal; onActivity: () => void; onEvent: (ev: StreamEvent) => void };
type Running = { requestId: string; ctrl: AbortController; stopping: Promise<boolean> | null; wake: () => void };
/** ``locked``: the vault closed meanwhile, so how the turn ended is asked again once it is open. */
type Outcome = { saved: boolean; info: Record<string, any>; error: string; locked?: boolean };
/** ``error`` may come with a saved turn (it was saved but could not be loaded). */
export type TurnEnd = Outcome & { session: Session | null };

/** No byte for this long, heartbeats included, means the stream is dead. */
const STREAM_DEAD_MS = 35_000;
/** After the app comes back to the foreground, a live stream delivers a heartbeat within this time. */
const RESUME_GRACE_MS = 12_000;
const ASK_EVERY_MS = 2_000;
/** The server may not have read the request yet, so "never seen" counts only when repeated. */
const UNSEEN_LIMIT = 3;

const IDLE: TurnState = { busy: false, lost: false, phase: '', steps: [], live: null, pendingUser: null, pendingReply: null, hideFrom: null, queue: null };
const states = new Map<string, TurnState>();
const running = new Map<string, Running>();
const listeners = new Set<() => void>();
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => { listeners.delete(l); };
};
const stateOf = (sid: string) => states.get(sid) || IDLE;
function update(sid: string, patch: Partial<TurnState> | null) {
  if (patch) states.set(sid, { ...stateOf(sid), ...patch });
  else states.delete(sid);
  listeners.forEach(l => l());
}

export const useTurnState = (sid: string | undefined) => useSyncExternalStore(subscribe, () => stateOf(sid || ''));

/** Follow the stream until it ends or dies. ``error`` is empty when only the server knows what happened. */
async function follow(session: Session, run: Running, stream: (io: TurnIo) => Promise<void>, speaker: string | null): Promise<Outcome> {
  const sid = session.id;
  const msg: Message = { speaker: speaker || NARRATOR, content: '' };
  const step = (label: string) => update(sid, { steps: [...stateOf(sid).steps, { label, at: performance.now() }] });
  const show = () => update(sid, { live: { ...msg } });
  const end: Outcome = { saved: false, info: {}, error: '' };
  const onEvent = (ev: StreamEvent) => {
    if (ev.type === 'phase') {
      update(sid, { phase: ev.label || '' });
      if (ev.label) step(ev.label);
    } else if (ev.type === 'director') {
      msg.speaker = ev.speaker || msg.speaker;
      msg.director = ev;
      if (session.mode !== 'single') step(`Đạo diễn chọn ${nameOf(session.pack, ev.speaker)}`);
      show();
    } else if (ev.type === 'reasoning') {
      if (!msg.reasoning) update(sid, { phase: 'Đang viết…' });
      msg.reasoning = String(msg.reasoning || '') + (ev.text || '');
      show();
    } else if (['usage', 'writer_route', 'xray', 'lore'].includes(ev.type)) {
      (msg as Record<string, unknown>)[ev.type] = ev;
      show();
    } else if (ev.type === 'content') {
      msg.content += ev.text || '';
      show();
    } else if (ev.type === 'reset_content') {
      msg.content = '';
      show();
    } else if (ev.type === 'commit') {
      end.saved = true;
      end.info = ev.info || {};
    } else if (ev.type === 'queue_state') update(sid, { queue: ev as unknown as QueueView });
    else if (ev.type === 'error') end.error = ev.text || 'Lượt chưa hoàn tất.';
    else if (ev.type === 'notice' && ev.text) update(sid, { phase: ev.text });
  };

  let lastByte = Date.now();
  let shownAt = document.visibilityState === 'visible' ? Date.now() : 0;
  const onVisible = () => { if (document.visibilityState === 'visible') shownAt = Date.now(); };
  document.addEventListener('visibilitychange', onVisible);
  const watchdog = window.setInterval(() => {
    const now = Date.now();
    const silent = now - lastByte > STREAM_DEAD_MS;
    const notResumed = shownAt > 0 && lastByte < shownAt && now - shownAt > RESUME_GRACE_MS;
    if (document.visibilityState === 'visible' && (silent || notResumed)) run.ctrl.abort();
  }, 1000);
  try {
    await stream({ requestId: run.requestId, signal: run.ctrl.signal, onActivity: () => { lastByte = Date.now(); }, onEvent });
  } catch (e) {
    if (e instanceof ApiError && e.status < 500) end.error = e.message; // refused: the turn never started
  } finally {
    window.clearInterval(watchdog);
    document.removeEventListener('visibilitychange', onVisible);
  }
  // What goes wrong after the commit (a trace not written) does not undo the saved turn.
  return end.saved ? { ...end, error: '' } : end;
}

/** Ask the server how a turn without a commit ended, for as long as it says the turn is running. */
async function settle(session: Session, run: Running, error: string, onWait: (phase: string) => void): Promise<Outcome> {
  const failed = (why: string): Outcome => ({ saved: false, info: {}, error: why });
  const asking = 'Mất kết nối, đang hỏi lại máy chủ…';
  if (!error && !run.stopping) onWait(asking); // on a dead connection the first answer takes a while
  for (let unseen = 0; ;) {
    const told = run.stopping ? await run.stopping : null;
    if (told === false) return failed('Đã dừng, nhưng chưa báo được cho máy chủ: lượt cũ có thể vẫn được lưu.');
    let turn: Awaited<ReturnType<typeof api.turnStatus>> | null = null;
    try {
      turn = await api.turnStatus(session.id, run.requestId);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return { ...failed(''), locked: true };
      if (e instanceof ApiError && e.status < 500) return failed(error || e.message);
    }
    if (turn?.status === 'saved') return { saved: true, info: turn.info || {}, error: '' };
    if (told) return failed('Đã dừng.');
    if (error) return failed(error);
    if (turn?.status === 'failed' || turn?.status === 'stopped') return failed(turn.reason || 'Lượt chưa hoàn tất.');
    unseen = turn?.status === 'unknown' ? unseen + 1 : 0;
    if (unseen >= UNSEEN_LIMIT) return failed('Lượt chưa tới được máy chủ, hoặc máy chủ vừa khởi động lại giữa lượt. Chưa có gì được lưu.');
    onWait(turn?.status === 'running' ? 'Mất kết nối, lượt vẫn đang chạy trên máy chủ…' : asking);
    if (!run.stopping) await new Promise<void>(r => { run.wake = r; window.setTimeout(r, ASK_EVERY_MS); });
  }
}

/** ``work``, or ``instead`` when it fails or takes longer than ``ms`` (a dead connection answers nothing at all). */
const within = <T, U>(ms: number, work: Promise<T>, instead: U): Promise<T | U> =>
  Promise.race([work.catch(() => instead), new Promise<U>(r => { window.setTimeout(() => r(instead), ms); })]);

/** A saved turn must be shown, so it is worth waiting for; after a failed one the screen already holds the session. */
async function loadSession(sid: string, saved: boolean): Promise<Session | null> {
  for (let left = saved ? 3 : 1; ; left--) {
    const s = await within(saved ? 15_000 : 5_000, api.session(sid), null);
    if (s || left <= 1) return s;
    await new Promise(r => window.setTimeout(r, 1000));
  }
}

/** Show the result in place of the running turn, in one render; hand the text back if it was not saved. */
async function finish(sid: string, end: Outcome, onSession: (s: Session) => void): Promise<TurnEnd> {
  if (end.locked) {
    running.delete(sid);
    update(sid, null);
    return { ...end, session: null };
  }
  const session = await loadSession(sid, end.saved);
  const { sent } = readDraft(sid);
  setDraft(sid, { sent: null });
  if (!end.saved && sent?.text) giveBack(sid, sent.text, sent.quote);
  running.delete(sid);
  flushSync(() => {
    if (session) onSession(session);
    update(sid, null);
  });
  const error = end.error || (end.saved && !session ? 'Lượt đã được lưu nhưng chưa tải lại được phiên. Mở lại phiên để xem.' : '');
  return { ...end, session, error };
}

function start(sid: string, requestId: string): Running {
  const run: Running = { requestId, ctrl: new AbortController(), stopping: null, wake: () => undefined };
  running.set(sid, run);
  return run;
}

/** Play one turn of a session. Resolves once its result is on screen; null when one is already running. */
export async function runTurn(o: {
  session: Session;
  /** What the player says; empty when the characters go on by themselves. */
  text: string;
  /** What returns to the box if the turn fails, when it is not ``text`` (a /say command). */
  typed?: string;
  quote?: Quote | null;
  speaker: string | null;
  regenIndex?: number | null;
  stream: (io: TurnIo) => Promise<void>;
  onSession: (s: Session) => void;
}): Promise<TurnEnd | null> {
  const sid = o.session.id;
  const sent = { text: o.typed ?? o.text, quote: o.quote || null };
  if (running.has(sid)) {
    if (sent.text) giveBack(sid, sent.text, sent.quote);
    return null;
  }
  const run = start(sid, newRequestId());
  setDraft(sid, { sent: { requestId: run.requestId, ...sent } });
  update(sid, {
    ...IDLE,
    busy: true,
    live: { speaker: o.speaker || NARRATOR, content: '' },
    steps: [{ label: 'Gửi lượt', at: performance.now() }],
    pendingUser: o.text || null,
    pendingReply: (o.text && o.quote) || null,
    hideFrom: o.regenIndex ?? null,
  });
  const seen = await follow(o.session, run, o.stream, o.speaker);
  const end = seen.saved ? seen : await settle(o.session, run, seen.error, phase => update(sid, { lost: true, phase }));
  return finish(sid, end, o.onSession);
}

/** Pick up a turn that was still running when the page was closed or reloaded. */
async function resumeTurn(session: Session, onSession: (s: Session) => void): Promise<TurnEnd | null> {
  const sid = session.id;
  const { sent } = readDraft(sid);
  if (!sent || running.has(sid)) return null;
  const run = start(sid, sent.requestId);
  const end = await settle(session, run, '', phase => update(sid, {
    busy: true, lost: true, phase, live: { speaker: NARRATOR, content: '' }, pendingUser: sent.text || null, pendingReply: sent.quote,
  }));
  return finish(sid, end, onSession);
}

export function useResumeTurn(session: Session | null, onSession: (s: Session) => void, onError: (text: string) => void) {
  const latest = useRef({ onSession, onError });
  latest.current = { onSession, onError };
  useEffect(() => {
    if (!session) return;
    resumeTurn(session, s => latest.current.onSession(s)).then(end => { if (end?.error) latest.current.onError(end.error); });
  }, [session?.id]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** Stop the running turn: the server drops it (a group's script then waits at that step). */
export function stopTurn(session: Session) {
  const run = running.get(session.id);
  if (!run || run.stopping) return;
  const asked = session.mode === 'single' ? api.stopTurn(session.id, run.requestId) : api.scriptQueue(session, 'stop', run.requestId);
  run.stopping = within(5_000, asked.then(() => true), false);
  run.ctrl.abort();
  run.wake();
}
