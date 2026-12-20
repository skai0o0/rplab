import { useSyncExternalStore } from 'react';

/** What the player typed, per session: kept until the server has saved it, also across a page reload. */

export type Quote = { turn_id: number; speaker: string; excerpt: string };
/** A message on its way: handed back to the box if its turn fails. */
export type Sent = { requestId: string; text: string; quote: Quote | null };
export type Draft = { text: string; quote: Quote | null; sent: Sent | null };

const KEY = 'rplab.v4.drafts';
const EMPTY: Draft = { text: '', quote: null, sent: null };
const listeners = new Set<() => void>();

function load(): Record<string, Draft> {
  try {
    return JSON.parse(localStorage.getItem(KEY) || '{}') || {};
  } catch {
    return {};
  }
}
let drafts = load();

function store(next: Record<string, Draft>) {
  drafts = next;
  try {
    localStorage.setItem(KEY, JSON.stringify(drafts));
  } catch { /* storage full or blocked: drafts still live until the page closes */ }
  listeners.forEach(l => l());
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => { listeners.delete(l); };
};

export const readDraft = (sid: string): Draft => ({ ...EMPTY, ...drafts[sid] });

export function setDraft(sid: string, patch: Partial<Draft>) {
  const next = { ...readDraft(sid), ...patch };
  const { [sid]: _old, ...rest } = drafts;
  store(next.text || next.quote || next.sent ? { ...rest, [sid]: next } : rest);
}

/** Put a message that did not go through back in the box, above anything typed since. */
export function giveBack(sid: string, text: string, quote: Quote | null = null) {
  const cur = readDraft(sid);
  setDraft(sid, { text: [text, cur.text].filter(Boolean).join('\n'), quote: cur.quote || quote });
}

export const clearDrafts = () => store({});

export const useDraftText = (sid: string) => useSyncExternalStore(subscribe, () => drafts[sid]?.text || '');
export const useDraftQuote = (sid: string) => useSyncExternalStore(subscribe, () => drafts[sid]?.quote || null);
