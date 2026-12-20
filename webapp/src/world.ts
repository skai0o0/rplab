import type { Clock, Pack, SimState } from './types';

export const NARRATOR = 'nguoi_dan_truyen';

export function nameOf(pack: Pack | null, id: string): string {
  if (!id) return '';
  if (id === 'user') return pack?.user?.name || 'Bạn';
  if (id === NARRATOR) return 'Dẫn truyện';
  return pack?.characters?.[id]?.meta?.name || id;
}

export function shortName(pack: Pack | null, id: string): string {
  const full = nameOf(pack, id);
  if (id === 'user' || id === NARRATOR) return full;
  const parts = full.trim().split(/\s+/);
  return parts.length > 2 ? parts.slice(-2).join(' ') : full;
}

export function castIds(pack: Pack | null): string[] {
  const chars = pack?.characters || {};
  const order = (pack?.cast || []).map(c => c.char_id).filter(id => id in chars);
  for (const id of Object.keys(chars)) if (!order.includes(id)) order.push(id);
  return order;
}

export function locations(pack: Pack | null, state: SimState | null) {
  return { ...(pack?.locations || {}), ...(state?.locations || {}) };
}

export function placeName(pack: Pack | null, state: SimState | null, id?: string | null): string {
  if (!id) return 'Không rõ';
  return locations(pack, state)[id]?.name || id;
}

export function userLocation(state: SimState | null): string | null {
  return state?.entities?.user?.location_id || null;
}

/** The place the scene is cut to, or null while it follows the player. */
export function cameraLocation(pack: Pack | null, state: SimState | null): string | null {
  const id = state?.camera?.location_id;
  return id && id !== userLocation(state) && locations(pack, state)[id] ? id : null;
}

/** NPCs standing where the player is (present, not travelling). */
export function presentHere(pack: Pack | null, state: SimState | null): string[] {
  const loc = userLocation(state);
  if (!loc || state?.entities?.user?.transit) return [];
  return castIds(pack).filter(id => {
    const e = state?.entities?.[id];
    return e && e.location_id === loc && !e.transit && (e.presence_mode || 'present') === 'present';
  });
}

export function formatClock(c?: Clock): string {
  if (!c) return '--:--';
  const hh = String(c.hour ?? 0).padStart(2, '0');
  const mm = String(c.minute ?? 0).padStart(2, '0');
  return `${hh}:${mm}`;
}

export function formatDate(c?: Clock): string {
  if (!c || c.day == null) return '';
  return `${c.day}/${c.month}${c.year ? '/' + c.year : ''}`;
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  return (parts.length > 1 ? parts[parts.length - 2][0] + parts[parts.length - 1][0] : name.slice(0, 2)).toUpperCase();
}

/** Stable hue per character for avatars. */
export function hueOf(id: string): number {
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}

/** Minimal roleplay formatting: *narration* -> italic, "speech" kept, line breaks. Escapes HTML. */
export function formatRp(text: string): string {
  const esc = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return esc
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\*([^*]+)\*/g, '<em>$1</em>')
    .replace(/\n/g, '<br>');
}
