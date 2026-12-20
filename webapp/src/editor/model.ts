// world-v2 draft model for the editor (same shape and checks as the legacy /editor page).
/* eslint-disable @typescript-eslint/no-explicit-any */
export type World = Record<string, any>;
export type Issue = { level: 'err' | 'warn'; at: string; text: string };

export const TENSION = ['Rất thoải mái', 'Bình thường', 'Hơi căng', 'Căng thẳng', 'Rất căng'];
export const LOCATION_TAGS = ['indoor', 'outdoor', 'public', 'private_possible'];
/** Ids of the engine's BARRIER_POOL (rplab/domains/pools.py): what is heard through the link. */
export const BARRIER_OPTIONS: [string, string][] = [
  ['door_ajar', 'Cửa khép hờ: nghe lõm bõm'],
  ['open_air', 'Thông thoáng: nghe rõ'],
  ['shared_room', 'Cùng một phòng: nghe rõ'],
  ['closed_curtain_glass', 'Vách mỏng, cửa đóng: nghe lõm bõm'],
  ['soundproof_locked', 'Cách âm: không nghe được'],
];
/** Names this editor wrote before; the engine reads them as the ids on the right. */
const OLD_BARRIERS: Record<string, string> = {
  open: 'open_air', curtain: 'closed_curtain_glass', thin_wall: 'closed_curtain_glass', closed_door: 'closed_curtain_glass', soundproof: 'soundproof_locked',
};
export const barrierId = (b?: string) => (b ? OLD_BARRIERS[b] || b : 'door_ajar');

export function slug(t: string): string {
  return (t || '').toLowerCase().replace(/đ/g, 'd').normalize('NFD').replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'nv';
}
export function uniq(base: string, taken: string[]): string {
  let id = base;
  for (let i = 2; taken.includes(id); i++) id = `${base}_${i}`;
  return id;
}

export const blankWorld = (): World => ({
  format: 'world-v2', id: 'the_gioi_moi',
  meta: { name: 'Thế giới mới', genre: 'Đời thường' },
  rules: { writing_style: '', world_rules: [] },
  user: { id: 'user', name: 'Bạn', aliases: [], persona: '' },
  clock: { mode: 'calendar', start: { year: 2027, month: 8, day: 30, hour: 12, minute: 30 } },
  locations: {}, lore: [], characters: {}, cast: [],
  relationships: { auto_bootstrap: true, edges: {} }, initial_facts: [],
  opening: { user_start_location: '', tension: 1, channel_type: 'in_person', narration: '' },
});

export const blankChar = (id: string, name: string): World => ({
  format: 'char-v2', id,
  meta: { name, aliases: [name.split(' ').pop()], age: 20, gender: 'nữ', fictional: true },
  core: { one_liner: '', personality: [], values: '', boundaries: [] },
  voice: {
    dialect: 'Trung tính', tone: '',
    pronoun_defaults: {
      close_peer: { self: 'tui', call: 'ông/bà' },
      elder_formal: { self: 'em', call: 'anh/chị' },
    },
    modes: {
      in_person: { style: 'Văn nói trực tiếp, lồng cử chỉ vào văn xuôi.', tics: [], samples: [] },
      texting: { style: 'Tin nhắn ngắn tách dòng.', samples: [] },
    },
  },
  appearance: { summary: '', outfits: { default: 'Trang phục thường ngày' } },
  modules: [],
});

export const blankCast = (id: string): World => ({ char_id: id, role_in_world: '', start_location: '', start_outfit: 'default', goal: '', secrets: [] });

/** Fill every field the editor reads, keeping whatever the source already had. */
export function normalize(raw: World | null): World {
  const w: World = { ...blankWorld(), ...(raw || {}) };
  w.format = 'world-v2';
  w.meta = { name: 'Thế giới mới', genre: '', ...w.meta };
  w.rules = { writing_style: '', world_rules: [], ...w.rules };
  if (w.rules.world_laws && typeof w.rules.world_laws === 'object') {
    w.rules.world_laws = { roles: {}, access_rules: [], ...w.rules.world_laws };
  }
  w.user = { id: 'user', name: 'Bạn', aliases: [], persona: '', ...w.user };
  w.clock = { mode: 'calendar', ...w.clock };
  w.clock.start = { year: 2027, month: 8, day: 30, hour: 12, minute: 30, ...w.clock.start };
  w.locations = w.locations || {};
  w.lore = w.lore || [];
  w.characters = w.characters || {};
  w.cast = (w.cast || []).map((c: World) => ({ ...blankCast(c.char_id), ...c, secrets: c.secrets || [] }));
  for (const c of w.cast) {
    const base = blankChar(c.char_id, c.char_id);
    const ch = { ...base, ...(w.characters[c.char_id] || {}) };
    ch.meta = { ...base.meta, ...ch.meta };
    ch.core = { ...base.core, ...ch.core };
    ch.voice = { ...base.voice, ...ch.voice, modes: { ...base.voice.modes, ...(ch.voice?.modes || {}) } };
    ch.voice.modes.in_person = { ...base.voice.modes.in_person, ...ch.voice.modes.in_person };
    ch.voice.modes.texting = { ...base.voice.modes.texting, ...ch.voice.modes.texting };
    ch.appearance = { ...base.appearance, ...ch.appearance };
    ch.modules = ch.modules || [];
    w.characters[c.char_id] = ch;
  }
  w.relationships = { auto_bootstrap: true, edges: {}, ...w.relationships };
  w.relationships.edges = w.relationships.edges || {};
  w.initial_facts = w.initial_facts || [];
  w.opening = { user_start_location: '', tension: 1, channel_type: 'in_person', narration: '', ...w.opening };
  return w;
}

export function issues(w: World): Issue[] {
  const out: Issue[] = [];
  const ids: string[] = w.cast.map((c: World) => c.char_id);
  if (!String(w.meta.name || '').trim()) out.push({ level: 'err', at: 'general', text: 'Thế giới chưa có tên.' });
  if (!Object.keys(w.locations).length) out.push({ level: 'err', at: 'places', text: 'Chưa có địa điểm nào.' });
  if (!w.cast.length) out.push({ level: 'err', at: 'chars', text: 'Chưa có nhân vật nào.' });
  const op = w.opening;
  if (op.user_start_location && !(op.user_start_location in w.locations)) out.push({ level: 'err', at: 'opening', text: `Mở đầu: địa điểm "${op.user_start_location}" không tồn tại.` });
  if (!op.user_start_location) out.push({ level: 'warn', at: 'opening', text: 'Chưa chọn vị trí bắt đầu của người chơi.' });
  if (!String(op.narration || '').trim()) out.push({ level: 'warn', at: 'opening', text: 'Chưa có lời dẫn mở đầu.' });
  w.cast.forEach((entry: World, i: number) => {
    const ch = w.characters[entry.char_id] || blankChar(entry.char_id, entry.char_id);
    const at = `char:${i}`;
    const nm = ch.meta.name || ch.id;
    if (!/^[a-z0-9_]+$/.test(ch.id)) out.push({ level: 'err', at, text: `${nm}: id chỉ gồm a-z, 0-9, _` });
    if (ids.indexOf(ch.id) !== i) out.push({ level: 'err', at, text: `${nm}: trùng id "${ch.id}"` });
    if (!String(ch.meta.name || '').trim()) out.push({ level: 'err', at, text: `${nm}: thiếu tên.` });
    if (!String(ch.core.one_liner || '').trim()) out.push({ level: 'err', at, text: `${nm}: thiếu mô tả một dòng.` });
    if (!(ch.core.personality || []).length) out.push({ level: 'err', at, text: `${nm}: thiếu tính cách.` });
    if (ch.meta.fictional !== true) out.push({ level: 'err', at, text: `${nm}: phải xác nhận nhân vật hư cấu.` });
    if (String(ch.core.one_liner || '').length > 140) out.push({ level: 'warn', at, text: `${nm}: mô tả một dòng dài hơn 140 ký tự.` });
    if (!entry.start_location) out.push({ level: 'warn', at, text: `${nm}: chưa có vị trí bắt đầu.` });
    else if (!(entry.start_location in w.locations)) out.push({ level: 'err', at, text: `${nm}: vị trí bắt đầu "${entry.start_location}" không tồn tại.` });
    for (const [slot, loc] of Object.entries(entry.schedule_hint || {}) as [string, string][])
      if (!(loc in w.locations)) out.push({ level: 'err', at, text: `${nm}: lịch sinh hoạt (${slot}) trỏ tới "${loc}" không tồn tại.` });
  });
  return out;
}

export function addChar(w: World, name: string): number {
  const id = uniq(slug(name.split(' ').pop() || name), w.cast.map((c: World) => c.char_id));
  w.characters[id] = blankChar(id, name.trim());
  w.cast.push(blankCast(id));
  return w.cast.length - 1;
}

/** Give a character a new id everywhere it is referenced. */
export function renameChar(w: World, i: number, raw: string): void {
  const entry = w.cast[i];
  const old = entry.char_id;
  const nid = uniq(slug(raw), w.cast.filter((_: World, k: number) => k !== i).map((c: World) => c.char_id));
  if (nid === old) return;
  entry.char_id = nid;
  w.characters[nid] = { ...w.characters[old], id: nid };
  delete w.characters[old];
  const edges = w.relationships.edges;
  if (old in edges) { edges[nid] = edges[old]; delete edges[old]; }
  for (const s of Object.values(edges) as World[]) if (old in s) { s[nid] = s[old]; delete s[old]; }
  for (const s of entry.secrets || []) s.known_by = (s.known_by || []).map((k: string) => (k === old ? nid : k));
  for (const f of w.initial_facts) f.known_by = (f.known_by || []).map((k: string) => (k === old ? nid : k));
  for (const l of Object.values(w.locations) as World[]) if (Array.isArray(l.owners)) l.owners = l.owners.map((o: string) => (o === old ? nid : o));
}

export function deleteChar(w: World, i: number): void {
  const id = w.cast[i].char_id;
  w.cast.splice(i, 1);
  delete w.characters[id];
  delete w.relationships.edges[id];
  for (const s of Object.values(w.relationships.edges) as World[]) delete s[id];
  for (const l of Object.values(w.locations) as World[]) if (Array.isArray(l.owners)) l.owners = l.owners.filter((o: string) => o !== id);
}

/** Doors and routes point at places by id: follow a rename, drop the ones to a deleted place (`to` null). */
function relink(w: World, from: string, to: string | null): void {
  for (const l of Object.values(w.locations) as World[]) {
    for (const kind of ['adjacent', 'routes']) {
      if (!Array.isArray(l[kind])) continue;
      l[kind] = l[kind].map((e: World | string) => (typeof e === 'string' ? { to: e } : e))
        .map((e: World) => (e.to === from ? { ...e, to } : e)).filter((e: World) => e.to);
    }
  }
}

/** Rename a location id and every reference to it. */
export function renameLocation(w: World, old: string, raw: string): string {
  const nid = uniq(slug(raw), Object.keys(w.locations).filter(k => k !== old));
  if (nid === old) return old;
  const copy: World = {};
  for (const [k, v] of Object.entries(w.locations) as [string, World][]) {
    if (v.parent === old) v.parent = nid;
    copy[k === old ? nid : k] = v;
  }
  w.locations = copy;
  relink(w, old, nid);
  if (w.opening.user_start_location === old) w.opening.user_start_location = nid;
  for (const c of w.cast) {
    if (c.start_location === old) c.start_location = nid;
    for (const slot of Object.keys(c.schedule_hint || {})) if (c.schedule_hint[slot] === old) c.schedule_hint[slot] = nid;
  }
  for (const rule of w.rules?.world_laws?.access_rules || []) {
    if (Array.isArray(rule.locations)) rule.locations = rule.locations.map((l: string) => (l === old ? nid : l));
  }
  return nid;
}

export function deleteLocation(w: World, id: string): void {
  const parent = w.locations[id]?.parent || null;
  delete w.locations[id];
  for (const v of Object.values(w.locations) as World[]) if (v.parent === id) v.parent = parent;
  relink(w, id, null);
  if (w.opening.user_start_location === id) w.opening.user_start_location = '';
  for (const c of w.cast) {
    if (c.start_location === id) c.start_location = '';
    for (const slot of Object.keys(c.schedule_hint || {})) if (c.schedule_hint[slot] === id) delete c.schedule_hint[slot];
    if (c.schedule_hint && !Object.keys(c.schedule_hint).length) delete c.schedule_hint;
  }
  for (const rule of w.rules?.world_laws?.access_rules || []) {
    if (Array.isArray(rule.locations)) rule.locations = rule.locations.filter((l: string) => l !== id);
  }
}

export function normalizeChar(raw: World | null): World {
  const name = String(raw?.meta?.name || 'Nhân vật mới').trim();
  const id = String(raw?.id || slug(name)).trim() || 'nv';
  const base = blankChar(id, name);
  const c: World = { ...base, ...(raw || {}), format: 'char-v2', id };
  c.meta = { ...base.meta, ...(raw?.meta || {}) };
  c.core = { ...base.core, ...(raw?.core || {}) };
  c.voice = {
    ...base.voice,
    ...(raw?.voice || {}),
    pronoun_defaults: { ...base.voice.pronoun_defaults, ...(raw?.voice?.pronoun_defaults || {}) },
    modes: {
      in_person: { ...base.voice.modes.in_person, ...(raw?.voice?.modes?.in_person || {}) },
      texting: { ...base.voice.modes.texting, ...(raw?.voice?.modes?.texting || {}) },
    },
  };
  c.appearance = {
    ...base.appearance,
    ...(raw?.appearance || {}),
    outfits: { ...base.appearance.outfits, ...(raw?.appearance?.outfits || {}) },
  };
  c.modules = Array.isArray(raw?.modules) ? raw.modules : [];
  c.greetings = Array.isArray(raw?.greetings) ? raw.greetings.map(String) : (raw?.first_mes ? [String(raw.first_mes)] : []);
  c.scenario = String(raw?.scenario ?? raw?.mo_dau?.boi_canh ?? '');
  return c;
}

export function charName(w: World, id: string): string {
  if (id === 'user') return w.user.name || 'Bạn';
  return w.characters[id]?.meta?.name || id;
}
