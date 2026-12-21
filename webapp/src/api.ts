import type { Message, Pack, Session, SessionMeta, SimState, StreamEvent, VaultInfo } from './types';

/** Fired when a call is refused with 401: the vault may be closed (a restarted server forgets open vaults). */
export const REFUSED = 'rplab:refused';

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
    if (status === 401) window.dispatchEvent(new Event(REFUSED));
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

const put = (url: string, data: unknown) =>
  fetch(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });

const del = (url: string) =>
  fetch(url, { method: 'DELETE' });

export type LibraryItemMeta = {
  id: string;
  kind: 'char' | 'world';
  slug: string;
  name: string;
  summary: string;
  avatar: string;
  version: number;
  created_at: number;
  updated_at: number;
  dialect?: string;
  age?: number | string | null;
  gender?: string;
  greetings_count?: number;
  genre?: string;
  cast_count?: number;
  location_count?: number;
  cast_avatars?: { id: string; name: string; avatar: string }[];
  source_cards?: Record<string, { source_card_id: string; source_card_version: number }>;
};

export type LibraryItem = LibraryItemMeta & { data: Record<string, any> };

export type VerifyIssue = {
  level: 'err' | 'warn';
  code: string;
  at: string;
  field?: string;
  message: string;
  suggestion?: string;
  fix?: { label: string; op: string; [k: string]: unknown } | null;
};

export type VerifyReport = {
  ok: boolean;
  errors: string[];
  warnings: string[];
  issues: VerifyIssue[];
  stats?: Record<string, number>;
};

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

/** text: edited freely; rules: edited inside a locked frame, never emptied; frame: locked structure the engine parses. */
export type PromptKind = 'text' | 'rules' | 'frame';
export type PromptItem = {
  group: string; title: string; desc?: string; placeholders?: string[];
  kind: PromptKind; locked: boolean; slots?: Record<string, string>; part_of?: { frame: string; slot: string }[];
  text: string; default_text: string; is_custom: boolean;
};
/** One AI role's whole system prompt, assembled the way the engine sends it now. */
export type PromptAssembled = { id: string; group: string; title: string; note: string; text: string; uses: string[] };
/** An edit left on a key the engine no longer has: it does nothing. */
export type PromptRetired = { key: string; text: string; note: string };
export type PromptStudio = {
  groups: { id: string; label: string; model?: string; desc?: string }[];
  items: Record<string, PromptItem>; custom_count: number;
  retired: PromptRetired[]; assembled: PromptAssembled[];
};

export type Persona = { id: string; name: string; gender: string; persona: string; is_default?: boolean };

export type PlaygroundConfig = {
  provider: string;
  model: string;
  base_url: string;
  temperature: number;
  top_p: number;
  max_tokens: number;
  reasoning: string;
  json_mode: boolean;
  or_providers: string;
  or_quant: string;
  or_fallbacks: boolean;
  venice_cache_key: string;
  include_venice_system_prompt: boolean;
};

export type PlaygroundChat = {
  id: string;
  title: string;
  system_prompt: string;
  messages: {
    id: string;
    role: 'user' | 'assistant';
    content: string;
    reasoning?: string;
    telemetry?: Record<string, any>;
    request?: { url: string; body: unknown };
  }[];
  updated_at: number;
};

export type PlaygroundState = {
  config: PlaygroundConfig;
  presets: { id: string; name: string; system_prompt: string }[];
  chats: PlaygroundChat[];
};

export const api = {
  spend: () => fetch('/v4/spend').then(r => json<{ today: SpendSummary; week: SpendSummary }>(r)),
  vaultStatus: () => fetch('/v4/vault/status').then(r => json<VaultInfo>(r)),
  unlock: (key: string) => post('/v4/vault/unlock', { key }).then(r => json<VaultInfo>(r)),
  lock: () => post('/v4/vault/lock', {}).then(r => json<VaultInfo>(r)),
  saveKeys: (keys: Record<string, string>) => post('/v4/vault/keys', keys).then(r => json<VaultInfo>(r)),

  sessions: (mode?: 'group' | 'single') =>
    fetch(`/api/db/sessions${mode ? `?mode=${mode}` : ''}`).then(r => json<{ sessions: SessionMeta[] }>(r)).then(b => b.sessions),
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

  /** How a turn ended: running, saved (with its handoff ``info``), failed, stopped, or unknown to this server. */
  turnStatus: (sessionId: string, requestId: string) =>
    fetch(`/v4/turns/status?session_id=${encodeURIComponent(sessionId)}&request_id=${encodeURIComponent(requestId)}`, { signal: AbortSignal.timeout(8_000) })
      .then(r => json<{ status: string; reason?: string; info?: Record<string, any> }>(r)),
  stopTurn: (sessionId: string, requestId: string) =>
    post('/v4/turns/stop', { session_id: sessionId, request_id: requestId }).then(r => json<{ ok: boolean }>(r)),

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
  sessionNpcAdapt: (body: {
    session_id: string;
    card_id?: string;
    char_card?: Record<string, any>;
    preferred_location?: string;
    preferred_role?: string;
    hint?: string;
    use_llm?: boolean;
  }) => post('/v4/session/npc/adapt', body).then(r => json<{ card: Record<string, any>; adaptation: Record<string, any>; cost: number }>(r)),
  sessionNpcAdd: (body: {
    session_id: string;
    simulation_revision: number;
    char_card: Record<string, any>;
    adaptation: Record<string, any>;
  }) => post('/v4/session/npc/add', body).then(r => json<{ ok: boolean; pack: Pack; state: SimState; info: Record<string, any> }>(r)),
  sessionNpcRemove: (body: {
    session_id: string;
    simulation_revision: number;
    char_id: string;
    mode?: 'depart' | 'purge';
    reason?: string;
  }) => post('/v4/session/npc/remove', body).then(r => json<{ ok: boolean; pack: Pack; state: SimState; info: Record<string, any> }>(r)),
  bootstrapRelations: (pack: unknown, options: Record<string, unknown>) =>
    post('/api/group/bootstrap', { pack, force_refresh: true, use_llm: true, options }).then(r => json<{ state?: SimState; cost?: number }>(r)),

  // ---- Creator Studio (/v4/library, /v4/creator, /v4/lore4) ----
  libraryList: (kind?: 'char' | 'world') =>
    fetch(`/v4/library${kind ? `?kind=${kind}` : ''}`).then(r => json<{ items: LibraryItemMeta[] }>(r)).then(b => b.items || []),
  libraryGet: (id: string) =>
    fetch(`/v4/library/${encodeURIComponent(id)}`).then(r => json<{ item: LibraryItem }>(r)).then(b => b.item),
  libraryCreate: (body: { kind?: 'char' | 'world'; data?: Record<string, any>; clone_from?: string }) =>
    post('/v4/library', body).then(r => json<{ item: LibraryItem }>(r)).then(b => b.item),
  libraryImport: (buf: ArrayBuffer, save = true) =>
    fetch(`/v4/library/import?save=${save ? '1' : '0'}`, { method: 'POST', body: buf })
      .then(r => json<{ kind: 'char' | 'world'; item: LibraryItem; warnings?: string[]; mo_dau?: { loi_dan?: string; boi_canh?: string } | null; converted?: boolean; is_png?: boolean }>(r)),
  librarySave: (id: string, data: Record<string, any>) =>
    put(`/v4/library/${encodeURIComponent(id)}`, { data }).then(r => json<{ item: LibraryItem }>(r)).then(b => b.item),
  libraryDelete: (id: string) =>
    del(`/v4/library/${encodeURIComponent(id)}`).then(r => json<{ ok: boolean }>(r)),

  creatorVerify: (kind: 'char' | 'world' | 'lore', data: unknown, world?: unknown) =>
    post('/v4/creator/verify', { kind, data, ...(world ? { world } : {}) }).then(r => json<VerifyReport>(r)),
  creatorQuickFix: (kind: 'char' | 'world', data: unknown, fix: unknown) =>
    post('/v4/creator/quick-fix', { kind, data, fix }).then(r => json<{ data: Record<string, any>; report: VerifyReport }>(r)),
  creatorPreview: (body: Record<string, unknown>) =>
    post('/v4/creator/preview', body).then(r => json<Record<string, any>>(r)),
  creatorAssist: (body: Record<string, unknown>) =>
    post('/v4/creator/assist', body).then(r => json<Record<string, any>>(r)),
  creatorAssistStream: async (
    body: Record<string, unknown>,
    onPhase?: (label: string) => void,
    signal?: AbortSignal,
  ): Promise<Record<string, any>> => {
    let result: Record<string, any> | null = null;
    await streamSse(
      '/v4/creator/assist-stream',
      body,
      ev => {
        if (ev.type === 'phase' && ev.label) onPhase?.(String(ev.label));
        else if (ev.type === 'done' && ev.result) result = ev.result as Record<string, any>;
        else if (ev.type === 'error') throw new ApiError(String(ev.text || 'Lỗi tạo bằng AI.'), 400);
      },
      { signal },
    );
    if (!result) throw new ApiError('Server không trả về kết quả từ AI.', 500);
    return result;
  },
  lore4SaveBook: async (book: unknown, prevId?: string) => {
    const res = await post('/v4/lore4/save-book', { book, ...(prevId ? { prev_id: prevId } : {}) });
    const body = await res.json().catch(() => null);
    if (!body || (!res.ok && !body.errors)) throw new ApiError(`HTTP ${res.status}`, res.status);
    return body as { ok: boolean; book?: Record<string, any>; books?: LoreBook[]; errors?: string[]; warnings?: string[] };
  },

  // ---- Single-Character Chat (/v4/personas, /v4/single/*) ----
  personas: () => fetch('/v4/personas').then(r => json<{ personas: Persona[] }>(r)).then(b => b.personas || []),
  savePersona: (p: Partial<Persona>) => post('/v4/personas', p).then(r => json<{ personas: Persona[]; persona: Persona }>(r)),
  deletePersona: (id: string) => del(`/v4/personas/${encodeURIComponent(id)}`).then(r => json<{ personas: Persona[] }>(r)),
  singleCreate: (body: Record<string, unknown>) =>
    post('/v4/single/create', body).then(r => json<{ ok: boolean; session_id: string; session: Session }>(r)),
  singleGreeting: (sessionId: string, body: { greeting_idx?: number; narration?: string }) =>
    post(`/v4/single/${encodeURIComponent(sessionId)}/greeting`, body).then(r => json<{ ok: boolean; session: Session }>(r)),
  singleConfig: (sessionId: string, body: Record<string, unknown>) =>
    post(`/v4/single/${encodeURIComponent(sessionId)}/config`, body).then(r => json<{ ok: boolean; state: SimState; pack: Pack }>(r)),
  singleTimeline: (sessionId: string, body: Record<string, unknown>) =>
    post(`/v4/single/${encodeURIComponent(sessionId)}/timeline`, body).then(r => json<Record<string, any>>(r)),
  singlePromote: (sessionId: string) =>
    post(`/v4/single/${encodeURIComponent(sessionId)}/promote`, {}).then(r => json<{ ok: boolean; item: LibraryItem }>(r)),

  // ---- LLM Test Playground (/v4/playground/*) ----
  playgroundGet: () => fetch('/v4/playground/state').then(r => json<{ state: PlaygroundState }>(r)).then(b => b.state),
  playgroundSave: (state: PlaygroundState) => put('/v4/playground/state', { state }).then(r => json<{ ok: boolean }>(r)),
};

/** Generic SSE POST streamer shared across Turn, Sandbox, Single Chat and Playground. */
export async function streamSse(
  url: string,
  body: unknown,
  onEvent: (ev: StreamEvent) => void,
  opts?: { signal?: AbortSignal; onActivity?: () => void },
): Promise<void> {
  const res = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: opts?.signal,
  });
  if (!res.ok || !res.body) {
    let errText = `HTTP ${res.status}`;
    try {
      const b = await res.json();
      if (b?.error) errText = String(b.error);
    } catch { /* ignore */ }
    throw new ApiError(errText, res.status);
  }
  const reader = res.body.getReader();
  // Aborting must end a read that is stuck on a dead connection, not only a pending fetch.
  const stop = () => { reader.cancel().catch(() => undefined); };
  opts?.signal?.addEventListener('abort', stop, { once: true });
  const dec = new TextDecoder();
  let buf = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      opts?.onActivity?.();
      buf += dec.decode(value, { stream: true });
      let k: number;
      while ((k = buf.indexOf('\n\n')) >= 0) {
        const line = buf.slice(0, k).trim();
        buf = buf.slice(k + 2);
        if (line.startsWith('data:')) onEvent(JSON.parse(line.slice(5)));
      }
    }
  } finally {
    opts?.signal?.removeEventListener('abort', stop);
  }
  if (opts?.signal?.aborted) throw new DOMException('Aborted', 'AbortError');
}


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
  director?: { director_note?: string };
  signal?: AbortSignal;
  /** Called for every chunk the server sends, heartbeats included. */
  onActivity?: () => void;
  /** The character message the player is answering; that character speaks next. */
  replyTo?: { turn_id: number } | null;
  /** Names this turn for the server, so a stop can reach it and its result can be asked for. */
  requestId: string;
  /** Called for every SSE frame. */
  onEvent: (ev: StreamEvent) => void;
};

export const newRequestId = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));

/** Stream one group turn. */
export async function streamTurn(req: TurnRequest): Promise<void> {
  const { session, depth, regenerateIndex } = req;
  const body = {
    session_id: session.id,
    ...(regenerateIndex != null ? { regenerate_index: regenerateIndex } : {}),
    request_id: req.requestId,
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
  await streamSse('/api/group/turn', body, req.onEvent, { signal: req.signal, onActivity: req.onActivity });
}
