import { motion } from 'motion/react';
import { useState } from 'react';
import { api } from '../api';
import type { Pack, SessionMeta, SimState, VaultInfo } from '../types';
import { castIds, locations, nameOf, userLocation } from '../world';
import { Avatar } from './Bubbles';
import { IconChevron, IconKey, IconLock } from './Icons';

export function VaultGate({ onOpen }: { onOpen: (v: VaultInfo) => void }) {
  const [key, setKey] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      onOpen(await api.unlock(key.trim()));
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="gate">
      <motion.form className="gate-card" onSubmit={submit} initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ type: 'spring', stiffness: 380, damping: 32 }}>
        <div className="gate-icon"><IconLock size={28} /></div>
        <h1>RP Lab</h1>
        <p className="muted">Nhập khóa vault để vào không gian của bạn.</p>
        <input type="password" autoComplete="current-password" value={key} onChange={e => setKey(e.target.value)} placeholder="Khóa vault" aria-label="Khóa vault" autoFocus />
        {err && <p className="error-text" role="alert">{err}</p>}
        <button type="submit" className="primary" disabled={busy || key.trim().length < 16}>{busy ? 'Đang mở…' : 'Mở vault'}</button>
      </motion.form>
    </div>
  );
}

export function SessionList({ sessions, current, onPick }: { sessions: SessionMeta[]; current?: string; onPick: (id: string) => void }) {
  if (!sessions.length) return <div className="panel"><p className="muted">Chưa có phiên nào. Tạo phiên mô phỏng V3 ở giao diện cũ (/group) rồi quay lại đây.</p></div>;
  return (
    <div className="panel">
      <h2>Phiên chơi</h2>
      <ul className="list">
        {sessions.map(s => (
          <li key={s.id}>
            <button type="button" className={s.id === current ? 'on' : ''} onClick={() => onPick(s.id)}>
              <span className="title">{s.title || s.id}</span>
              <span className="muted">{s.turn_count} lượt · {new Date(s.updated_at * 1000).toLocaleString('vi-VN')}</span>
              <IconChevron size={16} />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function MapTree({ pack, state }: { pack: Pack | null; state: SimState | null }) {
  const locs = locations(pack, state);
  const kids: Record<string, string[]> = {};
  const roots: string[] = [];
  for (const [id, node] of Object.entries(locs)) {
    const p = node.parent && locs[node.parent] ? node.parent : null;
    if (p) (kids[p] ||= []).push(id);
    else roots.push(id);
  }
  const people: Record<string, string[]> = {};
  for (const id of ['user', ...castIds(pack)]) {
    const l = state?.entities?.[id]?.location_id;
    if (l) (people[l] ||= []).push(id);
  }
  const here = userLocation(state);
  const Node = ({ id, depth }: { id: string; depth: number }) => (
    <li>
      <div className={`node ${id === here ? 'here' : ''}`} style={{ paddingLeft: 12 + depth * 16 }}>
        <span className="node-name">{locs[id]?.name || id}</span>
        <span className="node-people">
          {(people[id] || []).map(p => <span key={p} title={nameOf(pack, p)}><Avatar pack={pack} id={p} size={20} /></span>)}
        </span>
      </div>
      {kids[id] && <ul>{kids[id].map(k => <Node key={k} id={k} depth={depth + 1} />)}</ul>}
    </li>
  );
  return (
    <div className="panel">
      <h2>Bản đồ</h2>
      <ul className="tree">{roots.map(r => <Node key={r} id={r} depth={0} />)}</ul>
    </div>
  );
}

const KEY_LABELS: Record<string, string> = {
  OPENROUTER_API_KEY: 'OpenRouter (Logic, Decision, người viết)',
  GEMINI_API_KEY: 'Google AI Studio',
  VERTEX_API_KEY: 'Vertex AI',
};

export function WorldPanel({ vault, pack, onVault, onLocked }: { vault: VaultInfo; pack: Pack | null; onVault: (v: VaultInfo) => void; onLocked: () => void }) {
  const [vals, setVals] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState('');
  const save = async () => {
    try {
      onVault(await api.saveKeys(vals));
      setVals({});
      setMsg('Đã lưu (mã hóa bằng khóa vault của bạn).');
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  return (
    <div className="panel">
      <h2>Thế giới</h2>
      {pack ? (
        <>
          <p><strong>{pack.meta?.name || pack.world?.name || 'Thế giới hiện tại'}</strong></p>
          <ul className="people">{castIds(pack).map(id => <li key={id}><Avatar pack={pack} id={id} size={26} /> {nameOf(pack, id)}</li>)}</ul>
          <p className="muted">Sửa thế giới, nhân vật và quan hệ: dùng trình soạn ở giao diện cũ (<a href="/editor">/editor</a>) trong lúc trang mới hoàn thiện.</p>
        </>
      ) : <p className="muted">Chọn một phiên để xem thế giới.</p>}

      <h2><IconKey size={18} /> Vault “{vault.name}”</h2>
      <p className="muted">Key API chỉ dùng cho vault này. {vault.owner ? 'Vault chủ dự án: để trống thì dùng key trong .env của máy chủ.' : ''}</p>
      {Object.entries(KEY_LABELS).map(([k, label]) => (
        <label key={k} className="field">
          <span>{label} {vault.keys?.[k] ? <em className="ok">đã lưu</em> : null}</span>
          <input type="password" autoComplete="off" placeholder={vault.keys?.[k] ? '•••••••• (nhập để thay)' : 'Dán key'} value={vals[k] || ''} onChange={e => setVals(v => ({ ...v, [k]: e.target.value }))} />
        </label>
      ))}
      <div className="row-actions">
        <button type="button" className="primary" onClick={save} disabled={!Object.values(vals).some(Boolean)}>Lưu key</button>
        <button type="button" onClick={async () => { await api.lock(); onLocked(); }}><IconLock size={16} /> Khóa vault</button>
      </div>
      {msg && <p className="muted">{msg}</p>}
    </div>
  );
}
