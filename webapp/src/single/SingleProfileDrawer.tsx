/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useState } from 'react';
import { api, type LoreBook } from '../api';
import { IconCheck, IconGlobe, IconPlus, IconRegen } from '../components/Icons';
import type { Pack, Session, SimState } from '../types';
import { formatClock, hueOf, initials, locations } from '../world';

const MOODS: [string, string][] = [
  ['normal', 'Bình thường'], ['happy', 'Vui vẻ'], ['playful', 'Trêu ghẹo'],
  ['shy', 'Ngại ngùng'], ['anxious', 'Lo lắng'], ['sad', 'Buồn'], ['angry', 'Bực bội'],
];
const moodClass = (m?: string) => {
  if (m === 'happy' || m === 'playful') return 'mood-happy';
  if (m === 'anxious') return 'mood-anxious';
  if (m === 'angry') return 'mood-angry';
  if (m === 'sad' || m === 'shy') return 'mood-sad';
  return '';
};
const VIBES = ['relaxed', 'lively', 'awkward', 'sensual', 'dramatic', 'conflict', 'intimate'];

export function SingleProfileDrawer({
  session,
  onUpdated,
  onPromoted,
}: {
  session: Session;
  onUpdated: (patch: { state?: SimState; pack?: Pack; history?: any[] }) => void;
  onPromoted: (worldId: string) => void;
}) {
  const pack = session.pack;
  const state = session.state;
  const cid = pack.cast?.[0]?.char_id || '';
  const ch = (pack.characters?.[cid] || {}) as Record<string, any>;
  const ent = (state.entities?.[cid] || {}) as Record<string, any>;
  const edge = ((state.relationships as any)?.edges?.[cid]?.user || {}) as Record<string, any>;
  const outfits = Object.keys(ch.appearance?.outfits || { default: '' });
  const locs = locations(pack, state);

  const [selfPron, setSelfPron] = useState(edge.default?.self || '');
  const [callPron, setCallPron] = useState(edge.default?.call || '');
  const [relTag, setRelTag] = useState(edge.tag || '');
  const [relLevel, setRelLevel] = useState<number>(edge.level ?? 65);
  const [lorebooks, setLorebooks] = useState<LoreBook[]>([]);
  const [checkpoints, setCheckpoints] = useState<{ id: string; label: string }[]>([]);
  const [cpLabel, setCpLabel] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    setSelfPron(edge.default?.self || '');
    setCallPron(edge.default?.call || '');
    setRelTag(edge.tag || '');
    setRelLevel(edge.level ?? 65);
  }, [session.id, edge.default?.self, edge.default?.call, edge.tag, edge.level]);

  useEffect(() => {
    api.lore4().then(setLorebooks).catch(() => undefined);
    api.singleTimeline(session.id, { action: 'list' })
      .then(r => setCheckpoints(r.checkpoints || []))
      .catch(() => undefined);
  }, [session.id]);

  const applyConfig = async (body: Record<string, unknown>, note = '') => {
    setBusy(true);
    setMsg('');
    try {
      const r = await api.singleConfig(session.id, body);
      onUpdated({ state: r.state, pack: r.pack });
      if (note) setMsg(note);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const commitments: any[] = Array.isArray((state as any).commitments)
    ? (state as any).commitments.filter((c: any) => ['open', 'accepted'].includes(c.status))
    : [];
  const allowedLore: string[] | null = Array.isArray((state as any).single_lorebook_ids) ? (state as any).single_lorebook_ids : null;

  const curMood = String(ent.mood || 'normal');
  const curMoodLabel = MOODS.find(([k]) => k === curMood)?.[1] || curMood;

  return (
    <div className="panel sg-profile">
      <div className="sg-portrait">
        {ch.meta?.avatar
          ? <img className="avatar" src={ch.meta.avatar} alt={ch.meta?.name || cid} style={{ width: 72, height: 72 }} />
          : <span className="avatar avatar-text" style={{ width: 72, height: 72, fontSize: 22, ['--hue' as any]: hueOf(cid) }}>{initials(ch.meta?.name || cid)}</span>}
        <div>
          <h3>
            <span>{ch.meta?.name || cid}</span>
            {curMood !== 'normal' && <span className={`cd-mood ${moodClass(curMood)}`}>{curMoodLabel}</span>}
          </h3>
          <p className="muted">{ch.core?.one_liner || ''}</p>
          <small className="muted">
            {ch.voice?.dialect || 'Trung tính'} · {formatClock(state.clock)}
          </small>
        </div>
      </div>

      <AnimatePresence>
        {msg && (
          <motion.p className="system-note" role="status" initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>
            {msg}
          </motion.p>
        )}
      </AnimatePresence>

      <div className="sg-prof-sec">
        <h4>Cảnh & Trạng thái</h4>
        <div className="ed-grid">
          <label className="ed-field">
            <span>Địa điểm</span>
            <select value={ent.location_id || ''} disabled={busy} onChange={e => applyConfig({ location_id: e.target.value })}>
              {Object.entries(locs).map(([id, n]) => <option key={id} value={id}>{n.name || id}</option>)}
            </select>
          </label>
          <label className="ed-field">
            <span>Trang phục</span>
            <select value={ent.outfit || 'default'} disabled={busy} onChange={e => applyConfig({ outfit: e.target.value })}>
              {outfits.map(k => <option key={k} value={k}>{k}</option>)}
            </select>
          </label>
          <label className="ed-field">
            <span>Tâm trạng</span>
            <select value={ent.mood || 'normal'} disabled={busy} onChange={e => applyConfig({ mood: e.target.value })}>
              {MOODS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
          </label>
          <label className="ed-field">
            <span>Nhịp cảnh</span>
            <select value={String((state as any).scene_vibe || 'lively')} disabled={busy} onChange={e => applyConfig({ scene_vibe: e.target.value })}>
              {VIBES.map(v => <option key={v} value={v}>{v}</option>)}
            </select>
          </label>
        </div>
      </div>

      <div className="sg-prof-sec">
        <h4>Xưng hô & Quan hệ</h4>
        <div className="cd-meter">
          <span>Thân thiết</span>
          <div className="cd-bar"><span style={{ width: `${Math.min(100, Math.max(0, relLevel))}%` }} /></div>
          <b>{relLevel}</b>
        </div>
        <div className="ed-grid">
          <label className="ed-field"><span>Xưng</span><input value={selfPron} onChange={e => setSelfPron(e.target.value)} /></label>
          <label className="ed-field"><span>Gọi bạn</span><input value={callPron} onChange={e => setCallPron(e.target.value)} /></label>
          <label className="ed-field"><span>Quan hệ</span><input value={relTag} onChange={e => setRelTag(e.target.value)} /></label>
          <label className="ed-field"><span>Mức (0-100)</span><input type="number" min={0} max={100} value={relLevel} onChange={e => setRelLevel(Math.max(0, Math.min(100, +e.target.value || 0)))} /></label>
        </div>
        <button
          type="button"
          className="primary"
          disabled={busy}
          onClick={() => applyConfig({ pronouns: { self: selfPron, call: callPron, tag: relTag, level: relLevel } }, 'Đã khóa cặp xưng hô mới.')}
        >
          <IconCheck size={14} /> Lưu xưng hô
        </button>
      </div>

      {commitments.length > 0 && (
        <div className="sg-prof-sec">
          <h4>Việc đang nợ ({commitments.length})</h4>
          <ul className="sg-commit-list">
            {commitments.map(c => (
              <li key={c.id}><strong>{c.status}:</strong> {c.task}</li>
            ))}
          </ul>
        </div>
      )}

      {!!(ch.modules || []).length && (
        <details className="ed-more">
          <summary>Module nhân vật ({ch.modules.length})</summary>
          {ch.modules.map((m: any) => (
            <p key={m.id} className="muted"><strong>{m.type}:</strong> {m.content}</p>
          ))}
        </details>
      )}

      {lorebooks.length > 0 && (
        <details className="ed-more">
          <summary>Lorebook dùng trong phiên</summary>
          {lorebooks.map(b => {
            const on = allowedLore === null ? b.enabled : allowedLore.includes(b.id);
            return (
              <label key={b.id} className="ed-check">
                <input
                  type="checkbox"
                  checked={on}
                  onChange={e => {
                    const base = allowedLore === null ? lorebooks.filter(x => x.enabled).map(x => x.id) : allowedLore;
                    const next = e.target.checked ? [...new Set([...base, b.id])] : base.filter(x => x !== b.id);
                    applyConfig({ lorebook_ids: next });
                  }}
                />
                <span>{b.name}</span>
              </label>
            );
          })}
        </details>
      )}

      <div className="sg-prof-sec">
        <h4>Checkpoint</h4>
        <div className="ed-inline">
          <input value={cpLabel} onChange={e => setCpLabel(e.target.value)} placeholder="Tên điểm lưu…" aria-label="Tên checkpoint" />
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              const r = await api.singleTimeline(session.id, {
                action: 'checkpoint',
                label: cpLabel.trim() || `Lượt ${session.history.length}`,
                simulation_revision: state.simulation_revision || 0,
              });
              setCheckpoints(r.checkpoints || []);
              setCpLabel('');
            }}
          >
            <IconPlus size={14} /> Lưu
          </button>
        </div>
        {checkpoints.map(cp => (
          <motion.div key={cp.id} layout="position" className="sg-cp-row" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }}>
            <span>{cp.label}</span>
            <button
              type="button"
              onClick={async () => {
                if (!confirm(`Khôi phục về "${cp.label}"?`)) return;
                const r = await api.singleTimeline(session.id, {
                  action: 'restore',
                  checkpoint_id: cp.id,
                  simulation_revision: state.simulation_revision || 0,
                });
                onUpdated({ state: r.state, pack: r.pack, history: r.history });
              }}
            >
              <IconRegen size={13} /> Khôi phục
            </button>
          </motion.div>
        ))}
      </div>

      <div className="sg-prof-sec">
        <button
          type="button"
          className="ed-add"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              const r = await api.singlePromote(session.id);
              onPromoted(r.item.id);
            } catch (e) {
              setMsg((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <IconGlobe size={16} /> Mở rộng thành Thế giới nhóm
        </button>
      </div>
    </div>
  );
}
