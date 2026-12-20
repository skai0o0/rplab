import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { api, type RelocateMove } from '../api';
import { BARRIER_OPTIONS } from '../editor/model';
import { layoutMap, mapLinks, minutesFrom, NODE_H, NODE_W, type Link } from '../mapNetwork';
import type { Pack, Session, SimState } from '../types';
import { cameraLocation, castIds, locations, nameOf, shortName, userLocation } from '../world';
import { Avatar } from './Bubbles';
import { IconCamera, IconMinus, IconPlus, IconRegen, IconTarget } from './Icons';

const BARRIER_LABEL = Object.fromEntries(BARRIER_OPTIONS.map(([id, label]) => [id, label.split(':')[0]])); // without what is heard through it
const linkLabel = (l: Link) => (l.kind === 'door' ? BARRIER_LABEL[l.barrier || 'door_ajar'] || 'Thông cửa' : l.kind === 'route' ? 'Đường đi' : 'Cùng khu');

/**
 * The world as a network of places: doors, roads and what belongs where, with everybody on it. Drag to look
 * around, tap a place for its links; the camera can be sent there from the card below.
 */
export function MapPanel({ pack, state, session, busy, onState, onCamera }: {
  pack: Pack | null; state: SimState | null;
  /** With these the map offers a refresh: a cheap LLM re-reads the chat and fixes everyone's place. */
  session?: Session | null; busy?: boolean; onState?: (state: SimState) => void;
  /** Cut the scene to a place; null brings it back to the player. */
  onCamera?: (locationId: string | null) => void;
}) {
  const [fixing, setFixing] = useState(false);
  const [fix, setFix] = useState<{ moves: RelocateMove[]; cost: number } | null>(null);
  const [fixError, setFixError] = useState('');
  const [picked, setPicked] = useState<string | null>(null);
  useEffect(() => { setFix(null); setFixError(''); setPicked(null); }, [session?.id]);
  const refresh = async () => {
    if (!session || !onState) return;
    setFixing(true);
    setFixError('');
    setFix(null);
    try {
      const r = await api.relocate(session);
      onState(r.state);
      setFix({ moves: r.moves, cost: r.cost });
    } catch (e) {
      setFixError((e as Error).message || 'Không làm mới được vị trí.');
    } finally {
      setFixing(false);
    }
  };

  const places = locations(pack, state);
  // Only the shape of the map decides the drawing: a turn that moves people leaves every place where it was.
  const shape = JSON.stringify(Object.entries(places).map(([id, n]) => [id, n.parent, n.travel_min, n.adjacent, n.routes]));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const { links, pos } = useMemo(() => { const l = mapLinks(places); return { links: l, pos: layoutMap(places, l) }; }, [shape]);

  // Someone on the way is shown at where they are going, faded, not at the place they just left.
  const people: Record<string, string[]> = {};
  const coming = new Set<string>();
  for (const id of ['user', ...castIds(pack)]) {
    const e = state?.entities?.[id];
    const l = e?.transit?.to || e?.location_id;
    if (e?.transit?.to) coming.add(id);
    if (l) (people[l] ||= []).push(id);
  }
  const here = userLocation(state);
  const camera = cameraLocation(pack, state);
  const minutes = useMemo(() => minutesFrom(places, links, here), [links, here]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = picked && places[picked] ? picked : camera || here || Object.keys(places)[0] || null;

  return (
    <div className="panel">
      <div className="map-head">
        <h2>Bản đồ</h2>
        {session && onState && (
          <button type="button" className={`map-refresh ${fixing ? 'spin' : ''}`} onClick={refresh} disabled={fixing || busy}
            title="Đọc lại đoạn chat gần nhất để sửa vị trí mọi người (DeepSeek)" aria-label="Làm mới vị trí nhân vật">
            <IconRegen size={18} />
          </button>
        )}
      </div>
      {fixing && <p className="muted map-note">Đang đọc lại đoạn chat…</p>}
      {fixError && <p className="map-note map-error" role="alert">{fixError}</p>}
      {fix && (
        <div className="map-note">
          {fix.moves.length ? (
            <ul className="map-moves">
              {fix.moves.map(m => (
                <li key={m.id}><strong>{m.name}</strong>: {m.from_name} → {m.to_name}</li>
              ))}
            </ul>
          ) : <p className="muted">Vị trí đã khớp với đoạn chat, không cần sửa.</p>}
          <p className="muted">Chi phí ${fix.cost.toFixed(5)}</p>
        </div>
      )}
      {shown && (
        <>
          <Network key={session?.id} pos={pos} links={links} shown={shown} centre={camera || here || shown} onPick={setPicked}
            node={id => {
              const all = people[id] || [];
              return {
                name: places[id]?.name || id,
                className: `${id === here ? 'here' : ''} ${id === camera ? 'camera' : ''}`,
                label: `${places[id]?.name || id}${all.length ? `, có ${all.map(p => nameOf(pack, p)).join(', ')}` : ''}${id === camera ? ', camera đang ở đây' : ''}`,
                top: (
                  <>
                    {id === camera && <IconCamera size={14} />}
                    {all.slice(0, 4).map(p => <span key={p} className={coming.has(p) ? 'coming' : undefined}><Avatar pack={pack} id={p} size={20} /></span>)}
                    {all.length > 4 && <small>+{all.length - 4}</small>}
                  </>
                ),
              };
            }} />
          <p className="net-legend" aria-hidden><span className="door" />cửa, sát vách <span className="route" />đường đi <span className="belongs" />thuộc về</p>
          {placeCard(shown)}
        </>
      )}
    </div>
  );

  function placeCard(id: string) {
    const node = places[id];
    const up: string[] = [];
    for (let p = node.parent; p && places[p] && !up.includes(p); p = places[p].parent) up.unshift(p);
    const mine = links.filter(l => l.a === id || l.b === id).sort((x, y) => x.min - y.min);
    const there = people[id] || [];
    return (
      <section className="place-card" aria-label={`Chi tiết ${node.name || id}`}>
        <h3>{node.name || id}</h3>
        <p className="muted">
          {id === here ? 'Bạn đang ở đây' : minutes[id] != null ? `Cách bạn ${minutes[id]} phút` : 'Chưa có đường tới đây'}
          {up.length > 0 && ` · thuộc ${up.map(p => places[p].name || p).join(' › ')}`}
        </p>
        {!!node.aliases?.length && <p className="muted">Còn gọi là: {node.aliases.join(', ')}</p>}
        {there.length > 0 && (
          <p className="place-people">
            {there.map(p => <span key={p} className={coming.has(p) ? 'coming' : undefined}><Avatar pack={pack} id={p} size={22} />{shortName(pack, p)}{coming.has(p) ? ' (đang tới)' : ''}</span>)}
          </p>
        )}
        {onCamera && session && (id !== here || camera) && (
          <div className="place-actions">
            {id !== here && id !== camera && (
              <button type="button" className="pill-btn" disabled={busy} onClick={() => onCamera(id)}><IconCamera size={16} /> Quay cảnh ở đây</button>
            )}
            {camera && <button type="button" className="pill-btn" disabled={busy} onClick={() => onCamera(null)}><IconTarget size={16} /> Camera về chỗ bạn</button>}
          </div>
        )}
        {mine.length > 0 && (
          <ul className="place-links">
            {mine.map(l => {
              const to = l.a === id ? l.b : l.a;
              return (
                <li key={to}>
                  <button type="button" onClick={() => setPicked(to)}><span>{places[to].name || to}</span><small>{linkLabel(l)} · {l.min} phút</small></button>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    );
  }
}

type NodeView = { name: string; className: string; label: string; top: React.ReactNode };

/** The drawing itself: lines in SVG, places as buttons, all in one layer that is dragged and zoomed. */
function Network({ pos, links, shown, centre, node, onPick }: {
  pos: Record<string, { x: number; y: number }>; links: Link[]; shown: string; centre: string;
  node: (id: string) => NodeView; onPick: (id: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ x: 0, y: 0, k: 0.85 });
  const [size, setSize] = useState({ w: 320, h: 360 });
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const dragged = useRef(false);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  /** Bring a place to the middle, without showing empty space past the edge of the map. */
  const look = (id: string, k?: number) => setView(v => {
    const el = box.current;
    if (!el || !pos[id]) return v;
    const scale = k ?? v.k;
    const along = (axis: 'x' | 'y', frame: number, node: number) => {
      const all = Object.values(pos).map(p => p[axis]);
      const half = frame / scale / 2;
      const low = Math.min(...all) - node / 2 - 12 + half;
      const high = Math.max(...all) + node / 2 + 12 - half;
      return low > high ? (low + high) / 2 : Math.max(low, Math.min(high, pos[id][axis]));
    };
    return { x: -along('x', el.clientWidth, NODE_W), y: -along('y', el.clientHeight, NODE_H), k: scale };
  });
  // The whole map when it stays readable in this frame, otherwise the scene and what is around it. Only a new
  // scene or a new map does this: a frame that changes size must not undo where the player dragged to.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const span = (axis: 'x' | 'y') => { const all = Object.values(pos).map(p => p[axis]); return Math.max(...all) - Math.min(...all); };
    const fit = Math.min(el.clientWidth / (span('x') + NODE_W + 24), el.clientHeight / (span('y') + NODE_H + 24), 1);
    look(centre, fit >= 0.7 ? fit : 0.85);
  }, [centre, pos]); // eslint-disable-line react-hooks/exhaustive-deps

  const zoom = (by: number) => setView(v => ({ ...v, k: Math.max(0.35, Math.min(1.6, v.k * by)) }));
  // React's wheel listener is passive, and the page must not scroll while the map zooms.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => { e.preventDefault(); zoom(e.deltaY < 0 ? 1.12 : 1 / 1.12); };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);

  const down = (e: React.PointerEvent) => {
    if (!pointers.current.size) dragged.current = false;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
  };
  const move = (e: React.PointerEvent) => {
    const was = pointers.current.get(e.pointerId);
    if (!was) return;
    const dx = e.clientX - was.x;
    const dy = e.clientY - was.y;
    if (!dragged.current && Math.hypot(dx, dy) < 5) return; // a tap that trembles is still a tap
    if (!dragged.current) box.current?.setPointerCapture(e.pointerId);
    dragged.current = true;
    const other = [...pointers.current].find(([id]) => id !== e.pointerId)?.[1];
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (other) {
      const before = Math.hypot(was.x - other.x, was.y - other.y) || 1;
      zoom(Math.hypot(e.clientX - other.x, e.clientY - other.y) / before);
    } else setView(v => ({ ...v, x: v.x + dx / v.k, y: v.y + dy / v.k }));
  };
  const up = (e: React.PointerEvent) => { pointers.current.delete(e.pointerId); };

  return (
    <div className="net" ref={box} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      <div className="net-world" style={{ transform: `translate(${size.w / 2}px, ${size.h / 2}px) scale(${view.k}) translate(${view.x}px, ${view.y}px)` }}>
        <svg aria-hidden width="1" height="1">
          {links.map(l => {
            const a = pos[l.a];
            const b = pos[l.b];
            const on = l.a === shown || l.b === shown;
            return (
              <g key={`${l.a}|${l.b}`} className={`net-link ${l.kind} ${on ? 'on' : ''}`}>
                <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
                {on && l.kind !== 'door' && <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2} dy="0.35em">{l.min}′</text>}
              </g>
            );
          })}
        </svg>
        {Object.entries(pos).map(([id, p]) => {
          const n = node(id);
          return (
            <button key={id} type="button" className={`net-node ${n.className} ${id === shown ? 'picked' : ''}`} aria-label={n.label} aria-pressed={id === shown}
              style={{ left: p.x - NODE_W / 2, top: p.y - NODE_H / 2, width: NODE_W, height: NODE_H }}
              onClick={e => { if (e.detail === 0 || !dragged.current) onPick(id); }} onFocus={e => { if (e.currentTarget.matches(':focus-visible')) look(id); }}>
              <span className="net-people">{n.top}</span>
              <span className="net-name">{n.name}</span>
            </button>
          );
        })}
      </div>
      <div className="net-tools" onPointerDown={e => e.stopPropagation()}>
        <button type="button" onClick={() => zoom(1.25)} aria-label="Phóng to" title="Phóng to"><IconPlus size={16} /></button>
        <button type="button" onClick={() => zoom(0.8)} aria-label="Thu nhỏ" title="Thu nhỏ"><IconMinus size={16} /></button>
        <button type="button" onClick={() => look(centre)} aria-label="Về giữa cảnh" title="Về giữa cảnh"><IconTarget size={16} /></button>
      </div>
    </div>
  );
}
