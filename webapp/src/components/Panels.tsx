import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { api, type LibraryItemMeta, type RelocateMove } from '../api';
import type { Pack, Session, SessionMeta, SimState, VaultInfo } from '../types';
import { castIds, locations, nameOf, userLocation } from '../world';
import { Avatar } from './Bubbles';
import { Lorebooks } from './Lorebooks';
import { ModelSettings } from './ModelSettings';
import { PromptStudio } from './PromptStudio';
import type { Layout } from './Sidebars';
import { IconBook, IconBug, IconLayout, IconChevron, IconChip, IconClose, IconKey, IconLock, IconPen, IconPlus, IconRegen, IconSpark, IconTrash, IconUpload } from './Icons';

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

/** One saved session: open it, rename it in place, or delete it after a confirmation. */
function SessionRow({ s, current, onPick, onRename, onDelete }: {
  s: SessionMeta; current?: string; onPick: (id: string) => void;
  onRename: (id: string, title: string) => Promise<void>; onDelete: (id: string) => Promise<void>;
}) {
  const [mode, setMode] = useState<'view' | 'rename' | 'delete'>('view');
  const [title, setTitle] = useState(s.title || '');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const run = async (call: () => Promise<void>) => {
    setBusy(true);
    setErr('');
    try {
      await call();
      setMode('view');
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const rename = () => { if (title.trim()) run(() => onRename(s.id, title.trim())); };
  return (
    <motion.li layout="position" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} className="session-row">
      {mode === 'rename' ? (
        <form className="session-edit" onSubmit={e => { e.preventDefault(); rename(); }}>
          <input value={title} onChange={e => setTitle(e.target.value)} aria-label="Tên phiên" autoFocus
            onKeyDown={e => { if (e.key === 'Escape') setMode('view'); }} />
          <button type="submit" className="primary" disabled={busy || !title.trim()}>Lưu</button>
          <button type="button" disabled={busy} onClick={() => setMode('view')}>Thôi</button>
        </form>
      ) : (
        <div className="session-main">
          <button type="button" className={s.id === current ? 'on' : ''} onClick={() => onPick(s.id)}>
            <span className="title">
              {s.title || s.id}
              {s.mode === 'single' && <span className="sg-badge">1-1</span>}
            </span>
            <span className="muted">{s.turn_count} lượt · {new Date(s.updated_at * 1000).toLocaleString('vi-VN')}</span>
            <IconChevron size={16} />
          </button>
          <button type="button" className="icon-btn" aria-label={`Đổi tên ${s.title || s.id}`} onClick={() => { setTitle(s.title || ''); setMode('rename'); }}><IconPen size={17} /></button>
          <button type="button" className="icon-btn danger" aria-label={`Xóa ${s.title || s.id}`} onClick={() => setMode('delete')}><IconTrash size={17} /></button>
        </div>
      )}
      {mode === 'delete' && (
        <div className="session-confirm" role="alertdialog" aria-label="Xác nhận xóa phiên">
          <span>Xóa hẳn phiên này cùng lịch sử và ký ức của nó? Không khôi phục được.</span>
          <button type="button" className="danger" disabled={busy} onClick={() => run(() => onDelete(s.id))}>Xóa hẳn</button>
          <button type="button" disabled={busy} onClick={() => setMode('view')}>Thôi</button>
        </div>
      )}
      {err && <p className="error-text" role="alert">{err}</p>}
    </motion.li>
  );
}

export function SessionList({ sessions, current, onPick, onNew, onNewSingle, onRename, onDelete }: {
  sessions: SessionMeta[]; current?: string; onPick: (id: string) => void; onNew: () => void; onNewSingle: () => void;
  onRename: (id: string, title: string) => Promise<void>; onDelete: (id: string) => Promise<void>;
}) {
  const [filter, setFilter] = useState<'all' | 'group' | 'single'>('all');
  const shown = sessions.filter(s => filter === 'all' || s.mode === filter);
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Phiên chơi</h2>
        <div className="row-actions">
          <button type="button" className="pill-btn" onClick={onNewSingle}><IconPlus size={15} /> Chat 1-1</button>
          <button type="button" className="primary pill-btn" onClick={onNew}><IconPlus size={16} /> Phiên nhóm</button>
        </div>
      </div>
      <div className="seg" role="tablist" aria-label="Lọc loại phiên" style={{ margin: '0 0 10px' }}>
        {([
          ['all', `Tất cả (${sessions.length})`],
          ['group', `Nhóm (${sessions.filter(s => s.mode === 'group').length})`],
          ['single', `1-1 (${sessions.filter(s => s.mode === 'single').length})`],
        ] as const).map(([k, label]) => (
          <button key={k} type="button" role="tab" aria-selected={filter === k} className={`has-pill ${filter === k ? 'on' : ''}`} onClick={() => setFilter(k)}>
            <span>{label}</span>
            {filter === k && <motion.span layoutId="sess-filter-pill" className="seg-pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
          </button>
        ))}
      </div>
      {!shown.length && (
        <div className="empty-state">
          <div className="empty-state-icon"><IconSpark size={20} /></div>
          <strong>Chưa có phiên nào</strong>
          <p>Tạo cuộc trò chuyện đơn nhân vật 1-1 hoặc bước vào thế giới nhóm nhiều NPC.</p>
          <div className="row-actions">
            <button type="button" onClick={onNewSingle}><IconPlus size={15} /> Chat 1-1</button>
            <button type="button" className="primary" onClick={onNew}><IconPlus size={15} /> Phiên nhóm</button>
          </div>
        </div>
      )}
      <ul className="list">
        {shown.map(s => <SessionRow key={s.id} s={s} current={current} onPick={onPick} onRename={onRename} onDelete={onDelete} />)}
      </ul>
    </div>
  );
}

type Source = { key: string; label: string; sub: string; get: () => Promise<unknown> };

/** Bottom sheet: pick a world, the engine creates a V3 simulation session from it. */
export function NewSessionSheet({ open, onClose, onCreated, onEdit }: { open: boolean; onClose: () => void; onCreated: (id: string) => void; onEdit: () => void }) {
  const [draft, setDraft] = useState<Record<string, any> | null>(null);
  const [libWorlds, setLibWorlds] = useState<LibraryItemMeta[]>([]);
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState('');
  const [err, setErr] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!open) return;
    setErr('');
    api.editorDraft().then(setDraft).catch(() => setDraft(null));
    api.libraryList('world').then(setLibWorlds).catch(() => setLibWorlds([]));
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const create = async (key: string, get: () => Promise<unknown>) => {
    setBusy(key);
    setErr('');
    try {
      const { pack } = await api.loadWorld(await get());
      const name = title.trim() || pack.meta?.name || 'Thế giới mới';
      const r = await api.createSimulation(pack, name);
      setTitle('');
      onCreated(r.session_id);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy('');
    }
  };
  const fromFile = (f: File | undefined) => {
    if (!f) return;
    create('file', async () => JSON.parse((await f.text()).replace(/^\uFEFF/, '')));
    if (fileRef.current) fileRef.current.value = '';
  };

  const draftCast = (draft?.cast || []).length;
  const sources: Source[] = [
    ...libWorlds.map(w => ({
      key: `lib_${w.id}`,
      label: `${w.name} (v${w.version})`,
      sub: `${w.cast_count || 0} nhân vật · ${w.location_count || 0} địa điểm`,
      get: async () => (await api.libraryGet(w.id)).data,
    })),
    ...(draft && draftCast && !libWorlds.length ? [{ key: 'draft', label: `Bản đang soạn: ${draft.meta?.name || 'Thế giới mới'}`, sub: `${draftCast} nhân vật`, get: async () => draft }] : []),
    { key: 'ben_nghe', label: 'Mẫu: ĐH Bến Nghé', sub: 'Thế giới mẫu dùng cho bộ cảnh kiểm tra', get: () => api.sampleWorld('ben_nghe') },
    { key: 'hoa_phuong', label: 'Mẫu: Hoa Phượng', sub: 'Thế giới mẫu nhỏ', get: () => api.sampleWorld('hoa_phuong') },
  ];
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="sheet-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
          <motion.div className="sheet" role="dialog" aria-label="Phiên mới" onClick={e => e.stopPropagation()}
            initial={{ y: 40, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 40, opacity: 0 }} transition={{ type: 'spring', stiffness: 420, damping: 36 }}>
            <div className="sheet-head">
              <strong>Phiên mới</strong>
              <button type="button" className="icon-btn" onClick={onClose} aria-label="Đóng"><IconClose size={18} /></button>
            </div>
            <label className="field">
              <span>Tên phiên (để trống thì lấy tên thế giới)</span>
              <input value={title} onChange={e => setTitle(e.target.value)} placeholder="Ví dụ: Chiều thứ Sáu ở thư viện" />
            </label>
            <ul className="list">
              {sources.map(s => (
                <li key={s.key}>
                  <button type="button" disabled={!!busy} onClick={() => create(s.key, s.get)}>
                    <span className="title">{s.label}</span>
                    <span className="muted">{busy === s.key ? 'Đang tạo phiên…' : s.sub}</span>
                    <IconChevron size={16} />
                  </button>
                </li>
              ))}
              <li>
                <button type="button" disabled={!!busy} onClick={() => fileRef.current?.click()}>
                  <span className="title"><IconUpload size={15} /> Mở file thế giới</span>
                  <span className="muted">{busy === 'file' ? 'Đang tạo phiên…' : 'world-v2, rplab-world-1 (.json)'}</span>
                  <IconChevron size={16} />
                </button>
              </li>
              <li>
                <button type="button" disabled={!!busy} onClick={onEdit}>
                  <span className="title"><IconPen size={15} /> Soạn thế giới mới</span>
                  <span className="muted">Mở tab Soạn, xong bấm "Chơi ngay"</span>
                  <IconChevron size={16} />
                </button>
              </li>
            </ul>
            <input ref={fileRef} type="file" accept=".json" hidden onChange={e => fromFile(e.target.files?.[0])} />
            {err && <p className="error-text" role="alert">{err}</p>}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export function MapTree({ pack, state, session, busy, onState }: {
  pack: Pack | null; state: SimState | null;
  /** With these the map offers a refresh: a cheap LLM re-reads the chat and fixes everyone's place. */
  session?: Session | null; busy?: boolean; onState?: (state: SimState) => void;
}) {
  const [fixing, setFixing] = useState(false);
  const [fix, setFix] = useState<{ moves: RelocateMove[]; cost: number } | null>(null);
  const [fixError, setFixError] = useState('');
  useEffect(() => { setFix(null); setFixError(''); }, [session?.id]);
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
  const locs = locations(pack, state);
  const kids: Record<string, string[]> = {};
  const roots: string[] = [];
  for (const [id, node] of Object.entries(locs)) {
    const p = node.parent && locs[node.parent] ? node.parent : null;
    if (p) (kids[p] ||= []).push(id);
    else roots.push(id);
  }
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
  const Node = ({ id, depth }: { id: string; depth: number }) => (
    <li>
      <div className={`node ${id === here ? 'here' : ''}`} style={{ '--depth': depth } as React.CSSProperties}>
        <span className="node-name">{locs[id]?.name || id}</span>
        <span className="node-people">
          {(people[id] || []).map(p => (
            <span key={p} className={coming.has(p) ? 'coming' : undefined}
              title={coming.has(p) ? `${nameOf(pack, p)} · đang tới` : nameOf(pack, p)}>
              <Avatar pack={pack} id={p} size={20} />
            </span>
          ))}
        </span>
      </div>
      {kids[id] && <ul>{kids[id].map(k => <Node key={k} id={k} depth={depth + 1} />)}</ul>}
    </li>
  );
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
      <ul className="tree">{roots.map(r => <Node key={r} id={r} depth={0} />)}</ul>
    </div>
  );
}

/**
 * Avatars set in the editor after a session was created: copy them into this session's world
 * (only the pictures; state, memories and history stay as they are). Matches characters by id.
 */
function SyncAvatars({ pack, sessionId, onPack }: { pack: Pack; sessionId: string; onPack: (p: Pack) => void }) {
  const [draft, setDraft] = useState<Record<string, any> | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  useEffect(() => { api.editorDraft().then(setDraft).catch(() => setDraft(null)); }, [sessionId]);
  const changes: Record<string, string | null> = {};
  for (const id of castIds(pack)) {
    const want = draft?.characters?.[id]?.meta?.avatar || null;
    const have = pack.characters?.[id]?.meta?.avatar || null;
    if (draft?.characters?.[id] && want !== have) changes[id] = want;
  }
  const n = Object.keys(changes).length;
  if (!n && !msg) return null;
  const run = async () => {
    setBusy(true);
    setMsg('');
    try {
      const r = await api.setSessionAvatars(sessionId, changes);
      onPack(r.pack);
      setMsg(`Đã cập nhật ảnh đại diện cho ${n} nhân vật.`);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="row-actions">
      {n > 0 && <button type="button" onClick={run} disabled={busy}>{busy ? 'Đang cập nhật…' : `Cập nhật ảnh đại diện từ bản đang soạn (${n})`}</button>}
      {msg && <p className="muted">{msg}</p>}
    </div>
  );
}

const KEY_LABELS: Record<string, string> = {
  OPENROUTER_API_KEY: 'OpenRouter (Logic, Decision, người viết)',
  VENICE_API_KEY: 'Venice AI',
  GEMINI_API_KEY: 'Google AI Studio',
  VERTEX_API_KEY: 'Vertex AI',
  CUSTOM_API_KEY: 'OpenAI-compatible (tuỳ chỉnh)',
  LOGIC_API_KEY: 'Server Logic riêng (OpenAI-compatible)',
};

const WRITER_STYLES = [
  { key: 'concise', label: 'Ngắn gọn', sub: 'Như một tin chat: một nhịp hành động, rồi 1–3 câu thoại.' },
  { key: 'neutral', label: 'Trung tính', sub: '1–2 đoạn ngắn, khoảng 80–160 từ. Mặc định.' },
  { key: 'detailed', label: 'Chi tiết', sub: '2–4 đoạn giàu cảm quan, thoại xen hành động, có ý nghĩ thầm.' },
] as const;

function WriterStylePicker({ onSaved }: { onSaved: (settings: Record<string, unknown>) => void }) {
  const [style, setStyle] = useState<string | null>(null);
  const [msg, setMsg] = useState('');
  useEffect(() => {
    api.settings().then(r => setStyle(String((r.data as Record<string, unknown> | undefined)?.writer_style || 'neutral')))
      .catch(e => setMsg((e as Error).message));
  }, []);
  const pick = async (key: string) => {
    const prev = style;
    setStyle(key);
    setMsg('');
    try {
      // Settings are saved as one row: read it fresh so other options are kept.
      const cur = ((await api.settings()).data as Record<string, unknown>) || {};
      const next = { ...cur, writer_style: key };
      await api.saveSettings(next);
      onSaved(next);
      setMsg('Đã lưu. Lượt tiếp theo dùng văn phong này.');
    } catch (e) {
      setStyle(prev);
      setMsg((e as Error).message);
    }
  };
  if (style === null) return <p className="muted">{msg || 'Đang tải…'}</p>;
  return (
    <>
      <div className="style-pick" role="radiogroup" aria-label="Văn phong">
        {WRITER_STYLES.map(o => (
          <label key={o.key} className={style === o.key ? 'on' : ''}>
            <input type="radio" name="writer_style" value={o.key} checked={style === o.key} onChange={() => pick(o.key)} />
            <span><strong>{o.label}</strong><small>{o.sub}</small></span>
          </label>
        ))}
      </div>
      {msg && <p className="muted">{msg}</p>}
    </>
  );
}

export function WorldPanel({ vault, pack, sessionId, onPack, onVault, onLocked, debug, onDebug, onSettings, layout, onLayout }: {
  vault: VaultInfo; pack: Pack | null; sessionId?: string; onPack: (p: Pack) => void;
  onVault: (v: VaultInfo) => void; onLocked: () => void; debug: boolean; onDebug: (on: boolean) => void;
  onSettings: (settings: Record<string, any>) => void;
  layout: Layout; onLayout: (change: Partial<Layout>) => void;
}) {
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
          <p className="muted">Thế giới của phiên này được chép lúc tạo phiên. Sửa thế giới ở tab Soạn rồi tạo phiên mới để dùng bản sửa.</p>
          {sessionId && <SyncAvatars pack={pack} sessionId={sessionId} onPack={onPack} />}
        </>
      ) : <p className="muted">Chọn một phiên để xem thế giới.</p>}

      <h2><IconPen size={18} /> Văn phong</h2>
      <p className="muted">Độ dài và độ chi tiết của lời nhân vật khi gặp trực tiếp. Áp dụng cho mọi phiên trong vault này, từ lượt kế tiếp.</p>
      <WriterStylePicker onSaved={onSettings} />

      <h2><IconChip size={18} /> Model</h2>
      <p className="muted">Áp dụng cho mọi phiên trong vault này, từ lượt kế tiếp.</p>
      <ModelSettings onSaved={onSettings} />

      {vault.owner && (
        <>
          <h2><IconSpark size={18} /> Prompt</h2>
          <p className="muted">Lời dẫn engine gửi cho từng model. Một bộ cho cả server: mọi vault dùng chung, chỉ vault chủ sửa được. Áp dụng từ lượt kế tiếp.</p>
          <PromptStudio />
        </>
      )}

      <h2><IconBook size={18} /> Lorebook</h2>
      <p className="muted">Định dạng rplab-lore-1, dùng cho mọi phiên trong vault này. Chỉ mục khớp với cảnh mới được gửi cho model.</p>
      <Lorebooks />

      <h2><IconLayout size={18} /> Bố cục màn hình rộng</h2>
      <label className="ed-check">
        <input type="checkbox" checked={layout.left} onChange={e => onLayout({ left: e.target.checked })} />
        Luôn hiện Bản đồ ở cột trái khung chat
      </label>
      <label className="ed-check">
        <input type="checkbox" checked={layout.right} onChange={e => onLayout({ right: e.target.checked })} />
        Luôn hiện Nhân vật / Thế giới ở cột phải khung chat
      </label>
      <p className="muted">Chỉ áp dụng khi cửa sổ rộng từ 1200px. Trên điện thoại hoặc cửa sổ hẹp, mở hai khung này bằng nút ở hai đầu thanh cảnh trong tab Chat.</p>

      <h2><IconBug size={18} /> Debug</h2>
      <label className="ed-check">
        <input type="checkbox" checked={debug} onChange={e => onDebug(e.target.checked)} />
        Hiện model, thinking, quyết định của đạo diễn và chi phí dưới mỗi tin nhân vật
      </label>

      <h2><IconKey size={18} /> Vault “{vault.name}”</h2>
      <p className="muted">Key API chỉ dùng cho vault này. {vault.owner ? 'Vault chủ dự án: để trống thì dùng key trong .env của máy chủ.' : ''}</p>
      {Object.entries(KEY_LABELS).map(([k, label]) => (
        <label key={k} className="field">
          <span>{label} {vault.keys?.[k] ? <em className="ok">đã lưu</em> : null}</span>
          <input type="password" autoComplete="new-password" placeholder={vault.keys?.[k] ? '•••••••• (nhập để thay)' : 'Dán key'} value={vals[k] || ''} onChange={e => setVals(v => ({ ...v, [k]: e.target.value }))} />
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
