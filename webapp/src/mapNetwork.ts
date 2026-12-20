import type { Location } from './types';

/** The map as a network: who touches whom, and where each place is drawn. */
export type LinkKind = 'door' | 'route' | 'belongs';
export type Link = { a: string; b: string; kind: LinkKind; min: number; barrier?: string };
export type Point = { x: number; y: number };

export const NODE_W = 112;
export const NODE_H = 66;

type Places = Record<string, Location>;

/** One line per pair of places: a door wins over a route, a route over "belongs to". */
export function mapLinks(places: Places): Link[] {
  const out = new Map<string, Link>();
  const put = (a: string, b: string, link: Omit<Link, 'a' | 'b'>) => {
    if (a === b || !places[a] || !places[b]) return;
    const key = a < b ? `${a}|${b}` : `${b}|${a}`;
    if (!out.has(key)) out.set(key, { a, b, ...link });
  };
  for (const [id, n] of Object.entries(places)) {
    for (const e of n.adjacent || []) {
      const to = typeof e === 'string' ? e : e.to;
      put(id, to, { kind: 'door', min: typeof e === 'string' ? 1 : Math.max(1, e.travel_min ?? 1), barrier: typeof e === 'string' ? undefined : e.barrier });
    }
  }
  for (const [id, n] of Object.entries(places)) for (const r of n.routes || []) put(id, r.to, { kind: 'route', min: r.travel_min ?? 5 });
  for (const [id, n] of Object.entries(places)) if (n.parent) put(id, n.parent, { kind: 'belongs', min: Math.max(1, n.travel_min || 1) });
  return [...out.values()];
}

/** Shortest minutes from a place to every other one (same rule as the engine's `spatial.travel_times`). */
export function minutesFrom(places: Places, links: Link[], from: string | null): Record<string, number> {
  if (!from || !places[from]) return {};
  const near: Record<string, [string, number][]> = {};
  const join = (a: string, b: string, min: number) => { (near[a] ||= []).push([b, min]); (near[b] ||= []).push([a, min]); };
  for (const l of links) join(l.a, l.b, l.min);
  // A door or route hides the "belongs to" line between the same two places, but not its walking time.
  for (const [id, n] of Object.entries(places)) if (n.parent && places[n.parent]) join(id, n.parent, Math.max(1, n.travel_min || 1));
  const dist: Record<string, number> = { [from]: 0 };
  const open = new Set([from]);
  while (open.size) {
    const cur = [...open].reduce((m, id) => (dist[id] < dist[m] ? id : m));
    open.delete(cur);
    for (const [to, min] of near[cur] || []) {
      if (dist[cur] + min < (dist[to] ?? Infinity)) {
        dist[to] = dist[cur] + min;
        open.add(to);
      }
    }
  }
  return dist;
}

/**
 * Spring layout: linked places pull together (a longer walk is a longer line), all of them push apart, then
 * boxes that still overlap are moved off each other. No randomness, so a map always looks the same.
 */
export function layoutMap(places: Places, links: Link[]): Record<string, Point> {
  const ids = Object.keys(places);
  const pos: Record<string, Point> = {};
  ids.forEach((id, i) => {
    const r = 70 * Math.sqrt(i);
    const t = i * 2.399963; // golden angle: evenly spread start
    pos[id] = { x: r * Math.cos(t), y: r * Math.sin(t) };
  });
  const steps = 420;
  for (let s = 0; s < steps; s++) {
    const move: Record<string, Point> = {};
    for (const id of ids) move[id] = { x: -pos[id].x * 0.012, y: -pos[id].y * 0.012 };
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        const a = pos[ids[i]];
        const b = pos[ids[j]];
        const dx = a.x - b.x || 0.1;
        const dy = a.y - b.y || 0.1;
        const d2 = dx * dx + dy * dy;
        const f = Math.min(40, 26000 / d2) / Math.sqrt(d2);
        move[ids[i]].x += dx * f; move[ids[i]].y += dy * f;
        move[ids[j]].x -= dx * f; move[ids[j]].y -= dy * f;
      }
    }
    for (const l of links) {
      const a = pos[l.a];
      const b = pos[l.b];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 1;
      const want = l.kind === 'door' ? 112 : 122 + Math.min(l.min, 12) * 7;
      const f = ((d - want) / d) * (l.kind === 'door' ? 0.16 : l.kind === 'route' ? 0.05 : 0.035);
      move[l.a].x += dx * f; move[l.a].y += dy * f;
      move[l.b].x -= dx * f; move[l.b].y -= dy * f;
    }
    const heat = 34 * (1 - s / steps) + 1;
    for (const id of ids) {
      const m = move[id];
      const d = Math.hypot(m.x, m.y) || 1;
      const k = Math.min(d, heat) / d;
      pos[id].x += m.x * k;
      pos[id].y += m.y * k;
    }
  }
  for (let pass = 0; pass < 80; pass++) {
    let hit = false;
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        const a = pos[ids[i]];
        const b = pos[ids[j]];
        const ox = NODE_W + 10 - Math.abs(a.x - b.x);
        const oy = NODE_H + 10 - Math.abs(a.y - b.y);
        if (ox <= 0 || oy <= 0) continue;
        hit = true;
        if (ox < oy) {
          const k = (a.x < b.x ? -ox : ox) / 2;
          a.x += k; b.x -= k;
        } else {
          const k = (a.y < b.y ? -oy : oy) / 2;
          a.y += k; b.y -= k;
        }
      }
    }
    if (!hit) break;
  }
  return pos;
}
