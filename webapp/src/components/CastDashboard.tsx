import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { api, type LibraryItemMeta } from '../api';
import { loadImage } from '../avatar';
import { CropSheet } from '../editor/AvatarPicker';
import type { Pack, SimState } from '../types';
import { castIds, formatClock, formatDate, nameOf, placeName, presentHere, userLocation } from '../world';
import { Avatar } from './Bubbles';
import { IconPlus, IconTrash, IconUpload, IconWand } from './Icons';

/**
 * A character's picture in the dashboard: click (or drop an image on it) to upload and crop a new one.
 * The picture goes into this session's world, and into the editor draft when that draft has the same
 * character, so the next session made from the draft keeps it.
 */
function AvatarEdit({ pack, id, sessionId, onPack }: { pack: Pack; id: string; sessionId?: string; onPack?: (p: Pack) => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [menu, setMenu] = useState(false);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const url = pack.characters?.[id]?.meta?.avatar;
  const can = !!(sessionId && onPack);

  useEffect(() => {
    if (!menu) return;
    const off = (e: Event) => { if (!boxRef.current?.contains(e.target as Node)) setMenu(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenu(false); };
    document.addEventListener('pointerdown', off);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('pointerdown', off); document.removeEventListener('keydown', esc); };
  }, [menu]);

  if (!can) return <Avatar pack={pack} id={id} size={36} />;

  const open = async (f?: File | null) => {
    if (!f) return;
    setErr('');
    if (!f.type.startsWith('image/')) { setErr('Tệp này không phải ảnh.'); return; }
    try { setImg(await loadImage(f)); } catch (ex) { setErr((ex as Error).message); }
  };
  const apply = async (u: string | null) => {
    setBusy(true);
    setErr('');
    try {
      const r = await api.setSessionAvatars(sessionId!, { [id]: u });
      onPack!(r.pack);
      try {
        const draft = await api.editorDraft();
        const ch = draft?.characters?.[id];
        if (draft && ch && (ch.meta?.avatar || null) !== u) {
          ch.meta = { ...(ch.meta || {}) };
          if (u) ch.meta.avatar = u; else delete ch.meta.avatar;
          await api.saveEditor(draft);
        }
      } catch { /* the session already has it; the draft is a convenience */ }
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="cd-av" ref={boxRef}>
      <button type="button" className={`cd-av-btn ${over ? 'over' : ''} ${busy ? 'busy' : ''}`} disabled={busy}
        aria-label={`Đổi ảnh đại diện của ${nameOf(pack, id)}`} aria-haspopup={url ? 'menu' : undefined} aria-expanded={url ? menu : undefined}
        onClick={() => (url ? setMenu(m => !m) : fileRef.current?.click())}
        onDragOver={e => { if ([...e.dataTransfer.types].includes('Files')) { e.preventDefault(); setOver(true); } }}
        onDragLeave={() => setOver(false)}
        onDrop={e => { e.preventDefault(); setOver(false); open(e.dataTransfer.files?.[0]); }}>
        <Avatar pack={pack} id={id} size={36} />
        <span className="cd-av-badge" aria-hidden><IconUpload size={11} /></span>
      </button>
      <AnimatePresence>
        {menu && (
          <motion.div className="cd-av-menu" role="menu" initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.12 }}>
            <button type="button" role="menuitem" onClick={() => { setMenu(false); fileRef.current?.click(); }}><IconUpload size={15} /> Đổi ảnh</button>
            <button type="button" role="menuitem" className="danger" onClick={() => { setMenu(false); apply(null); }}><IconTrash size={15} /> Bỏ ảnh</button>
          </motion.div>
        )}
      </AnimatePresence>
      {err && <p className="error-text cd-av-err" role="alert">{err}</p>}
      <input ref={fileRef} type="file" accept="image/*" hidden onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; open(f); }} />
      <CropSheet img={img} onClose={() => setImg(null)} onDone={u => { setImg(null); apply(u); }} />
    </div>
  );
}

const MOOD: Record<string, string> = { normal: 'Bình thường', happy: 'Vui', anxious: 'Lo lắng', angry: 'Bực bội', sad: 'Buồn' };
const VIBE: Record<string, string> = {
  relaxed: 'Thư giãn', lively: 'Sôi nổi', awkward: 'Ngượng ngùng', sensual: 'Ám muội',
  dramatic: 'Kịch tính', conflict: 'Xung đột', intimate: 'Thân mật', shock: 'Chấn động',
};

function Meter({ label, value, tone }: { label: string; value: number; tone?: 'warn' }) {
  const v = Math.max(0, Math.min(100, Math.round(value)));
  return (
    <div className="cd-meter">
      <span>{label}</span>
      <span className="cd-bar" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={v} aria-label={label}>
        <span className={tone === 'warn' ? 'warn' : ''} style={{ width: `${v}%` }} />
      </span>
      <b>{v}</b>
    </div>
  );
}

/** Live stats of every character in the session: where, mood, doing what, how they see the player. */
export function CastDashboard({ pack, state, sessionId, onPack, onState }: {
  pack: Pack | null; state: SimState | null; sessionId?: string;
  onPack?: (p: Pack) => void;
  onState?: (s: SimState) => void;
}) {
  const [addOpen, setAddOpen] = useState(false);
  const [libChars, setLibChars] = useState<LibraryItemMeta[]>([]);
  const [selCardId, setSelCardId] = useState('');
  const [prefLoc, setPrefLoc] = useState('');
  const [prefRole, setPrefRole] = useState('');
  const [hint, setHint] = useState('');
  const [adaptBusy, setAdaptBusy] = useState(false);
  const [adaptPreview, setAdaptPreview] = useState<{ card: Record<string, any>; adaptation: Record<string, any>; cost: number } | null>(null);
  const [castErr, setCastErr] = useState('');
  const [removingId, setRemovingId] = useState<string | null>(null);

  useEffect(() => {
    if (!addOpen || libChars.length) return;
    api.libraryList('char').then(items => {
      setLibChars(items);
      if (items[0] && !selCardId) setSelCardId(items[0].id);
    }).catch(e => setCastErr((e as Error).message));
  }, [addOpen, libChars.length, selCardId]);

  if (!pack || !state) return <p className="muted cd-empty">Chọn một phiên để xem nhân vật.</p>;
  const st = state as any;
  const allCast = castIds(pack);
  const activeIds = allCast.filter(id => st.entities?.[id]?.status !== 'departed' && st.entities?.[id]?.presence_mode !== 'departed');
  const departedIds = allCast.filter(id => st.entities?.[id]?.status === 'departed' || st.entities?.[id]?.presence_mode === 'departed');
  const here = new Set(presentHere(pack, state));
  const ids = activeIds.sort((a, b) => Number(here.has(b)) - Number(here.has(a)));
  const edges = st.relationships?.edges || (pack as any).relationships?.edges || {};
  const tension = Math.max(0, Math.min(4, Number(st.tension ?? 1) || 0));
  const vibe = st.scene_vibe ? VIBE[st.scene_vibe] || st.scene_vibe : '';
  const canMutate = !!(sessionId && onPack && onState);
  const locs = Object.entries((st.locations || (pack as any).locations || {}) as Record<string, any>);
  const roles = Object.entries(((pack as any).rules?.world_laws?.roles || {}) as Record<string, any>);

  const runAdapt = async (useLlm: boolean) => {
    if (!sessionId || !selCardId) return;
    setAdaptBusy(true);
    setCastErr('');
    try {
      const res = await api.sessionNpcAdapt({
        session_id: sessionId,
        card_id: selCardId,
        preferred_location: prefLoc || undefined,
        preferred_role: prefRole || undefined,
        hint: hint.trim() || undefined,
        use_llm: useLlm,
      });
      setAdaptPreview(res);
    } catch (e) {
      setCastErr((e as Error).message);
    } finally {
      setAdaptBusy(false);
    }
  };

  const confirmAdd = async () => {
    if (!sessionId || !adaptPreview || !onPack || !onState) return;
    setAdaptBusy(true);
    setCastErr('');
    try {
      const res = await api.sessionNpcAdd({
        session_id: sessionId,
        simulation_revision: Number(st.simulation_revision || 0),
        char_card: adaptPreview.card,
        adaptation: adaptPreview.adaptation,
      });
      onPack(res.pack);
      onState(res.state);
      setAdaptPreview(null);
      setAddOpen(false);
      setHint('');
    } catch (e) {
      setCastErr((e as Error).message);
    } finally {
      setAdaptBusy(false);
    }
  };

  const removeNpc = async (cid: string, mode: 'depart' | 'purge') => {
    if (!sessionId || !onPack || !onState) return;
    setAdaptBusy(true);
    setCastErr('');
    try {
      const res = await api.sessionNpcRemove({
        session_id: sessionId,
        simulation_revision: Number(st.simulation_revision || 0),
        char_id: cid,
        mode,
      });
      onPack(res.pack);
      onState(res.state);
      setRemovingId(null);
    } catch (e) {
      setCastErr((e as Error).message);
    } finally {
      setAdaptBusy(false);
    }
  };

  return (
    <div className="cd">
      <div className="cd-scene">
        <div><strong>{formatClock(state.clock)}</strong> <span className="muted">{formatDate(state.clock)}</span></div>
        <div className="muted">{placeName(pack, state, userLocation(state))}{vibe ? ` · ${vibe}` : ''}</div>
        <div className="cd-tension" aria-label={`Độ căng ${tension}/4`}>
          <span className="muted">Độ căng</span>
          {[0, 1, 2, 3].map(i => <i key={i} className={i < tension ? 'on' : ''} />)}
        </div>
        {canMutate && (
          <div className="row-actions" style={{ marginTop: 8 }}>
            <button type="button" onClick={() => { setAddOpen(v => !v); setCastErr(''); }}>
              <IconPlus size={14} /> {addOpen ? 'Đóng thêm nhân vật' : 'Thêm nhân vật'}
            </button>
          </div>
        )}
      </div>

      {castErr && <p className="error-text" role="alert">{castErr}</p>}

      {addOpen && canMutate && (
        <div className="ed-card" style={{ marginBottom: 10 }}>
          <label className="field">
            <span>Chọn Card từ Thư viện</span>
            <select value={selCardId} onChange={e => { setSelCardId(e.target.value); setAdaptPreview(null); }}>
              {libChars.map(c => <option key={c.id} value={c.id}>{c.name} (v{c.version})</option>)}
            </select>
          </label>
          <div className="ed-grid">
            <label className="field">
              <span>Vị trí xuất hiện</span>
              <select value={prefLoc} onChange={e => setPrefLoc(e.target.value)}>
                <option value="">(Tự chọn theo luật)</option>
                {locs.map(([lid, node]) => <option key={lid} value={lid}>{node?.name || lid}</option>)}
              </select>
            </label>
            {roles.length > 0 && (
              <label className="field">
                <span>Vai vế (World Laws)</span>
                <select value={prefRole} onChange={e => setPrefRole(e.target.value)}>
                  <option value="">(Tự chọn)</option>
                  {roles.map(([rid, r]) => <option key={rid} value={rid}>{r?.label || rid}</option>)}
                </select>
              </label>
            )}
          </div>
          <label className="field">
            <span>Gợi ý bối cảnh vào (tùy chọn)</span>
            <input value={hint} onChange={e => setHint(e.target.value)} placeholder="Vd: Mới chuyển tới lớp, vừa được điều tới trực..." />
          </label>
          <div className="row-actions" style={{ marginTop: 6 }}>
            <button type="button" disabled={adaptBusy || !selCardId} onClick={() => runAdapt(true)}>
              <IconWand size={14} /> {adaptBusy ? 'Đang thích nghi…' : 'AI Thích nghi'}
            </button>
            <button type="button" disabled={adaptBusy || !selCardId} onClick={() => runAdapt(false)}>
              Thích nghi nhanh ($0)
            </button>
          </div>
          {adaptPreview && (
            <div className="st-subblock" style={{ marginTop: 8 }}>
              <p className="muted">
                <strong>{adaptPreview.card?.meta?.name}</strong> → <code>{adaptPreview.adaptation.start_location}</code>
                {adaptPreview.adaptation.social_role ? ` · vai: ${adaptPreview.adaptation.social_role}` : ''}
              </p>
              <label className="field">
                <span>Vai trò trong thế giới</span>
                <input
                  value={adaptPreview.adaptation.role_in_world || ''}
                  onChange={e => setAdaptPreview(p => p ? { ...p, adaptation: { ...p.adaptation, role_in_world: e.target.value } } : p)}
                />
              </label>
              <label className="field">
                <span>Mục tiêu</span>
                <input
                  value={adaptPreview.adaptation.goal || ''}
                  onChange={e => setAdaptPreview(p => p ? { ...p, adaptation: { ...p.adaptation, goal: e.target.value } } : p)}
                />
              </label>
              <label className="field">
                <span>Sự kiện xuất hiện</span>
                <input
                  value={adaptPreview.adaptation.entry_event || ''}
                  onChange={e => setAdaptPreview(p => p ? { ...p, adaptation: { ...p.adaptation, entry_event: e.target.value } } : p)}
                />
              </label>
              <div className="row-actions" style={{ marginTop: 6 }}>
                <button type="button" className="primary" disabled={adaptBusy} onClick={confirmAdd}>
                  <IconPlus size={14} /> Đưa vào phiên
                </button>
                <button type="button" onClick={() => setAdaptPreview(null)}>Hủy</button>
              </div>
            </div>
          )}
        </div>
      )}

      <ul className="cd-list">
        {ids.map(id => {
          const e: any = state.entities?.[id] || {};
          const ch: any = pack.characters?.[id] || {};
          const rel = edges[id]?.user;
          const mood = e.mood || 'normal';
          const outfit = e.outfit ? ch.appearance?.outfits?.[e.outfit] || e.outfit : '';
          const where = e.transit ? `Đang tới ${placeName(pack, state, e.transit.to)}` : here.has(id) ? 'Ở cạnh bạn' : placeName(pack, state, e.location_id);
          // What they are up to away from the player (the hourly off-screen pulse).
          const doing: string = !here.has(id) && !e.transit ? (state as any).offscreen?.doing?.[id]?.text || '' : '';
          const phys = Object.entries(e.physical_state || {}).filter(([, v]) => v !== null && v !== '' && v !== false);
          return (
            <li key={id} className={`cd-card ${here.has(id) ? 'near' : ''}`}>
              <div className="cd-head">
                <AvatarEdit pack={pack} id={id} sessionId={sessionId} onPack={onPack} />
                <div className="cd-name">
                  <strong>{nameOf(pack, id)}</strong>
                  <span className="muted">{where}</span>
                  {doing && <span className="cd-doing">{doing}</span>}
                </div>
                <span className={`cd-mood mood-${mood}`}>{MOOD[mood] || mood}{e.mood_intensity > 1 ? ` ×${e.mood_intensity}` : ''}</span>
                {canMutate && (
                  <button
                    type="button"
                    className="icon-btn"
                    title="Rời thế giới"
                    aria-label={`Rời thế giới: ${nameOf(pack, id)}`}
                    onClick={() => setRemovingId(cur => (cur === id ? null : id))}
                  >
                    <IconTrash size={14} />
                  </button>
                )}
              </div>
              {removingId === id && canMutate && (
                <div className="row-actions" style={{ marginBottom: 6 }}>
                  <button type="button" disabled={adaptBusy} onClick={() => removeNpc(id, 'depart')}>Rời đi (giữ ký ức)</button>
                  <button type="button" className="danger" disabled={adaptBusy} onClick={() => removeNpc(id, 'purge')}>Gỡ hẳn</button>
                  <button type="button" onClick={() => setRemovingId(null)}>Hủy</button>
                </div>
              )}
              {e.activity && <p className="cd-line"><span className="muted">Đang làm</span> {e.activity}</p>}
              {outfit && <p className="cd-line cd-clamp" title={String(outfit)}><span className="muted">Trang phục</span> {String(outfit)}</p>}
              {phys.length > 0 && <div className="cd-chips">{phys.map(([k, v]) => <span key={k}>{v === true ? k : `${k}: ${String(v)}`}</span>)}</div>}
              {rel && (
                <div className="cd-rel">
                  {rel.tag && <p className="cd-line"><span className="muted">Với bạn</span> {rel.tag}</p>}
                  <Meter label="Thân thiết" value={rel.level ?? 50} />
                  <Meter label="Tin tưởng" value={rel.trust ?? 50} />
                  <Meter label="Va chạm" value={rel.friction ?? 0} tone="warn" />
                  {rel.default?.self && <p className="cd-line muted">Xưng “{rel.default.self}”, gọi bạn “{rel.default.call}”</p>}
                </div>
              )}
            </li>
          );
        })}
      </ul>

      {departedIds.length > 0 && (
        <details className="ed-more" style={{ marginTop: 8 }}>
          <summary className="muted">Đã rời thế giới ({departedIds.length})</summary>
          <ul className="muted" style={{ paddingLeft: 18 }}>
            {departedIds.map(id => <li key={id}>{nameOf(pack, id)}</li>)}
          </ul>
        </details>
      )}
    </div>
  );
}
