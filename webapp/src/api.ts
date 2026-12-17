import type { Message, Pack, Session, SessionMeta, SimState, StreamEvent, VaultInfo } from './types';

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

async function json<T>(res: Response): Promise<T> {
  let body: any = null;
  try {
    body = await res.json();
  } catch {
    /* empty body */
  }
  if (!res.ok || (body && body.error)) throw new ApiError((body && body.error) || `HTTP ${res.status}`, res.status);
  return body as T;
}

const post = (url: string, data: unknown) =>
  fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });

export type RelocateMove = { id: string; name: string; from: string | null; from_name: string; to: string; to_name: string; evidence: string };

export type LoreBook = {
  id: string; name: string; description?: string; enabled: boolean; format: string;
  entries: { id: string; title: string; kind: string; on: string; keys: string[] }[];
};

export type SpendRow = {
  name: string | null; calls: number; cost: number; prompt_tokens: number; cached_tokens: number;
  completion_tokens: number; reasoning_tokens: number; failed: number;
};
export type SpendSummary = { total: SpendRow; by_purpose: SpendRow[]; by_model: SpendRow[]; by_route: SpendRow[] };

export type PromptItem = {
  group: string; title: string; desc?: string; placeholders?: string[];
  text: string; default_text: string; is_custom: boolean;
};
export type PromptStudio = { groups: { id: string; label: string; desc?: string }[]; items: Record<string, PromptItem>; custom_count: number };

export const api = {
  spend: () => fetch('/v4/spend').then(r => json<{ today: SpendSummary; week: SpendSummary }>(r)),
  vaultStatus: () => fetch('/v4/vault/status').then(r => json<VaultInfo>(r)),
  unlock: (key: string) => post('/v4/vault/unlock', { key }).then(r => json<VaultInfo>(r)),
  lock: () => post('/v4/vault/lock', {}).then(r => json<VaultInfo>(r)),
  saveKeys: (keys: Record<string, string>) => post('/v4/vault/keys', keys).then(r => json<VaultInfo>(r)),

  sessions: () => fetch('/api/db/sessions?mode=group').then(r => json<{ sessions: SessionMeta[] }>(r)).then(b => b.sessions),
  renameSession: (id: string, title: string) => post('/api/db/session/rename', { id, title }).then(r => json<{ ok: boolean; title: string }>(r)),
  /** Deletes the session with its snapshots, traces and memories: it cannot be undone. */
  deleteSession: (id: string) => post('/api/db/session/delete', { id }).then(r => json<{ ok: boolean }>(r)),

  /** The prompt registry (one file for the whole server; only the owner vault may change it). */
  prompts: () => fetch('/api/prompts').then(r => json<PromptStudio>(r)),
  savePrompts: (updates: Record<string, { text: string }>) => post('/api/prompts', { updates }).then(r => json<PromptStudio>(r)),
  resetPrompts: (keys: string[]) => post('/api/prompts', { action: 'reset', keys }).then(r => json<PromptStudio>(r)),
  resetAllPrompts: () => post('/api/prompts', { action: 'reset_all' }).then(r => json<PromptStudio>(r)),
  session: (id: string) => fetch(`/api/db/session?id=${encodeURIComponent(id)}`).then(r => json<{ session: Session } & Session>(r)).then(b => (b.session || b) as Session),
  saveSettings: (data: Record<string, unknown>) => post('/api/db/settings', { scope: 'group', data }).then(r => json<{ ok: boolean }>(r)),
  /** Model ids a provider offers (OpenRouter, Decision models on OpenRouter, agy-byom, Google…). */
  models: (provider: string, baseUrl = '') => fetch(`/api/models?provider=${encodeURIComponent(provider)}${baseUrl ? `&base_url=${encodeURIComponent(baseUrl)}` : ''}`)
    .then(r => json<{ models?: string[]; items?: { id: string; label?: string }[] }>(r))
    .then(b => (b.items && b.items.length ? b.items : (b.models || []).map(id => ({ id, label: id })))),
  lore4: () => fetch('/api/db/lore4').then(r => json<{ books: LoreBook[] }>(r)).then(b => b.books || []),
  /** Import one rplab-lore-1 file. A refused file answers 400 with the reasons, not an exception. */
  lore4Import: async (book: unknown) => {
    const res = await post('/api/db/lore4/import', { book });
    const body = await res.json().catch(() => null);
    if (!body || (!res.ok && !body.errors)) throw new ApiError(`HTTP ${res.status}`, res.status);
    return body as { ok: boolean; replaced?: boolean; book?: LoreBook; books?: LoreBook[]; errors?: string[]; warnings?: string[] };
  },
  lore4Update: (change: { id: string; enabled?: boolean; delete?: boolean }) =>
    post('/api/db/lore4/update', change).then(r => json<{ books: LoreBook[] }>(r)).then(b => b.books || []),
  lore4Export: (id: string) => fetch(`/api/db/lore4/export?id=${encodeURIComponent(id)}`).then(r => json<unknown>(r)),
  settings: () => fetch('/api/db/settings?scope=group').then(r => json<{ data?: Record<string, unknown> } & Record<string, unknown>>(r)),

  event: (session: Session, locationId: string | null, text: string) =>
    post('/api/group/event', { session_id: session.id, simulation_revision: session.state.simulation_revision || 0, location_id: locationId, text })
      .then(r => json<{ state?: SimState; history?: Message[] }>(r)),

  /** Read-only slash commands (/state, /mind, /mem, /ooc, /pronoun, /help): returns the printed text. */
  async command(session: Session, command: string, options: Record<string, unknown>): Promise<string> {
    const res = await post('/api/group/command', { command, pack: session.pack, state: session.state, history: rpHistory(session.history), options });
    if (!res.ok || !res.body) throw new ApiError(`HTTP ${res.status}`, res.status);
    const text = await res.text();
    let out = '';
    for (const chunk of text.split('\n\n')) {
      const line = chunk.trim();
      if (!line.startsWith('data:')) continue;
      const ev = JSON.parse(line.slice(5));
      if (ev.type === 'content') out += ev.text || '';
      else if (ev.type === 'cmd_meta' && ev.snapshot && !out) out = String(ev.snapshot);
      else if (ev.type === 'error') throw new ApiError(ev.text || 'Lệnh lỗi', 500);
    }
    return out;
  },

  /** Rewrite one saved message (player or character); later turns stay, their traces are invalidated. */
  editMessage: (session: Session, index: number, content: string) =>
    post('/api/group/simulation/edit', { session_id: session.id, simulation_revision: session.state.simulation_revision || 0, index, content })
      .then(r => json<{ ok: boolean; state: SimState; history: Message[] }>(r)),

  /** Map refresh: DeepSeek reads the recent chat and puts everyone where it says they are. */
  relocate: (session: Session) =>
    post('/api/group/simulation/relocate', { session_id: session.id, simulation_revision: session.state.simulation_revision || 0 })
      .then(r => json<{ ok: boolean; state: SimState; moves: RelocateMove[]; cost: number }>(r)),

  /** Rate a character message 1-5 (0 clears). Never touches the session revision, so it is safe mid-turn. */
  react: (session: Session, turnId: number, level: number) =>
    post('/api/group/simulation/react', { session_id: session.id, turn_id: turnId, level })
      .then(r => json<{ ok: boolean; reactions: Record<string, number> }>(r)).then(b => b.reactions || {}),

  deleteMessage: (session: Session, index: number) =>
    post('/api/group/simulation/delete', { session_id: session.id, simulation_revision: session.state.simulation_revision || 0, index })
      .then(r => json<{ ok: boolean; state: SimState; history: Message[]; state_restored?: boolean }>(r)),

  /** Stop the running step (it is not saved; the script waits there) or drop the rest of the script. */
  scriptQueue: (session: Session, action: 'stop' | 'cancel', requestId?: string) =>
    post('/api/group/simulation/script', { session_id: session.id, action, ...(requestId ? { request_id: requestId } : {}) })
      .then(r => json<{ ok: boolean; state?: SimState }>(r)),

  director: (session: Session, command: string) =>
    post('/api/group/director', { session_id: session.id, simulation_revision: session.state.simulation_revision || 0, command })
      .then(r => json<{ ok: boolean; summary: string; state: SimState }>(r)),

  // ---- creating sessions and editing worlds ----
  loadWorld: (world: unknown) => post('/api/group/load', world).then(r => json<{ pack: Pack; warnings?: string[] }>(r)),
  sampleWorld: (key: 'hoa_phuong' | 'ben_nghe') => fetch(`/api/group/sample_world?world=${key}`).then(r => json<Record<string, any>>(r)),
  createSimulation: (pack: Pack, title: string) =>
    post('/api/group/simulation/create', { pack, state: (pack as any).state || {}, history: [], title, living_world_enabled: true })
      .then(r => json<{ ok: boolean; session_id: string; title: string }>(r)),
  editorDraft: () => fetch('/api/db/editor?id=current').then(r => json<{ draft: { world?: Record<string, any> } | null }>(r)).then(b => b.draft?.world || null),
  saveEditor: (world: unknown) => post('/api/db/editor', { id: 'current', world }).then(r => json<unknown>(r)),
  importCard: (buf: ArrayBuffer, existingIds: string[]) =>
    fetch('/api/group/card', { method: 'POST', body: buf, headers: { 'X-Existing-Ids': encodeURIComponent(JSON.stringify(existingIds)) } })
      .then(r => json<{ char: Record<string, any>; mo_dau?: { loi_dan?: string; boi_canh?: string } | null }>(r)),
  /** Upload an avatar the browser already cropped; returns its URL. */
  uploadAvatar: (img: Blob) => fetch('/v4/avatar', { method: 'POST', body: img, headers: { 'Content-Type': img.type || 'application/octet-stream' } })
    .then(r => json<{ url: string }>(r)).then(b => b.url),
  /** Change only the avatars inside an existing session's world. */
  setSessionAvatars: (sessionId: string, avatars: Record<string, string | null>) =>
    post('/v4/session/avatars', { session_id: sessionId, avatars }).then(r => json<{ ok: boolean; pack: Pack }>(r)),
  bootstrapRelations: (pack: unknown, options: Record<string, unknown>) =>
    post('/api/group/bootstrap', { pack, force_refresh: true, use_llm: true, options }).then(r => json<{ state?: SimState; cost?: number }>(r)),
};


/** History as the engine expects it (same mapping as the legacy page). */
export function rpHistory(history: Message[]) {
  return history
    .filter(m => m.in_context !== false && m.speaker !== 'command')
    .map(m => ({
      turn_id: m.turn_id, speaker: m.speaker, content: m.content, channel_type: m.channel_type, witnesses: m.witnesses,
      ...(m.delivery_state ? { delivery_state: m.delivery_state } : {}),
      ...(m.observers ? { observers: m.observers } : {}),
      ...(m.events ? { events: m.events } : {}),
    }));
}

export type TurnRequest = {
  session: Session;
  options: Record<string, unknown>;
  userMsg: string;
  forceSpeaker?: string | null;
  forceReason?: string | null;
  depth: number;
  regenerateIndex?: number | null;
  director?: { camera_location?: string; director_note?: string };
  signal?: AbortSignal;
  /** Called for every chunk the server sends, heartbeats included. */
  onActivity?: () => void;
  /** The character message the player is answering; that character speaks next. */
  replyTo?: { turn_id: number } | null;
  /** Names this turn for the server, so a stop can reach it. */
  requestId?: string;
};

export const newRequestId = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));

/** Stream one turn; calls ``onEvent`` for every SSE frame. */
export async function streamTurn(req: TurnRequest, onEvent: (ev: StreamEvent) => void): Promise<void> {
  const { session, depth, regenerateIndex } = req;
  const body = {
    session_id: session.id,
    ...(regenerateIndex != null ? { regenerate_index: regenerateIndex } : {}),
    request_id: req.requestId || newRequestId(),
    pack: session.pack as Pack,
    state: session.state,
    history: regenerateIndex != null ? [] : rpHistory(session.history),
    user_msg: req.userMsg,
    turn_source: depth > 0 ? 'npc_chain' : 'user',
    channel_override: 'auto',
    force_speaker: req.forceSpeaker || null,
    force_reason: req.forceReason || null,
    options: req.options,
    ...(req.replyTo && req.userMsg ? { reply_to: { turn_id: req.replyTo.turn_id } } : {}),
    ...(depth === 0 ? req.director || {} : {}),
  };
  const res = await fetch('/api/group/turn', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: req.signal,
  });
  if (!res.ok || !res.body) throw new ApiError(`HTTP ${res.status}`, res.status);
  const reader = res.body.getReader();
  // Aborting must end a read that is stuck on a dead connection, not only a pending fetch.
  const stop = () => { reader.cancel().catch(() => undefined); };
  req.signal?.addEventListener('abort', stop, { once: true });
  const dec = new TextDecoder();
  let buf = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      req.onActivity?.();
      buf += dec.decode(value, { stream: true });
      let k: number;
      while ((k = buf.indexOf('\n\n')) >= 0) {
        const line = buf.slice(0, k).trim();
        buf = buf.slice(k + 2);
        if (line.startsWith('data:')) onEvent(JSON.parse(line.slice(5)));
      }
    }
  } finally {
    req.signal?.removeEventListener('abort', stop);
  }
  if (req.signal?.aborted) throw new DOMException('Aborted', 'AbortError');
}
