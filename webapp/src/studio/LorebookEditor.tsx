/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useState } from 'react';
import { api, type LibraryItemMeta, type LoreBook, type VerifyReport } from '../api';
import { IconAlert, IconBook, IconCheck, IconDownload, IconPlus, IconTrash, IconUpload } from '../components/Icons';
import { Area, Check, ListField, Select, Text } from '../editor/fields';

const KINDS: [string, string][] = [
  ['fact', 'Sự thật (fact)'],
  ['place', 'Địa điểm (place)'],
  ['character', 'Nhân vật (character)'],
  ['rule', 'Luật lệ (rule)'],
  ['style', 'Văn phong (style)'],
  ['situational', 'Tình huống (situational)'],
];
const ACTIVATIONS: [string, string][] = [
  ['mention', 'Từ khóa (mention)'],
  ['always', 'Luôn bật (always)'],
  ['scene', 'Theo cảnh (scene)'],
];
const CHANNELS: [string, string][] = [
  ['', '(Mọi kênh)'],
  ['in_person', 'Gặp trực tiếp'],
  ['texting', 'Nhắn tin'],
];
const VIBES = ['relaxed', 'lively', 'awkward', 'sensual', 'dramatic', 'conflict', 'intimate', 'shock'];

function download(name: string, data: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function toEditable(raw: Record<string, any>): Record<string, any> {
  return {
    format: 'rplab-lore-1',
    name: raw.name || 'Lorebook mới',
    description: raw.description || '',
    entries: (raw.entries || []).map((e: any) => ({
      id: e.id || '',
      title: e.title || '',
      kind: e.kind || 'fact',
      content: e.content || '',
      activate: {
        on: e.activate?.on || e.on || 'mention',
        keys: e.activate?.keys || e.keys || [],
        require: {
          channel: e.activate?.require?.channel || e.channel || '',
          vibe: e.activate?.require?.vibe || e.vibe || [],
        },
      },
      about: e.about || [
        ...((e.chars || []).map((c: string) => `char:${c}`)),
        ...((e.locs || []).map((l: string) => `loc:${l}`)),
      ],
      known_by: e.known_by || ['all'],
      priority: e.priority ?? 50,
      sticky: e.sticky ?? 0,
      links: e.links || [],
      enabled: e.enabled !== false,
    })),
  };
}

export function LorebookEditor({ worlds }: { worlds: LibraryItemMeta[] }) {
  const [books, setBooks] = useState<LoreBook[]>([]);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, any> | null>(null);
  const [refWorldId, setRefWorldId] = useState('');
  const [refWorld, setRefWorld] = useState<Record<string, any> | null>(null);
  const [report, setReport] = useState<VerifyReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const reduce = useReducedMotion();

  const reload = async () => {
    try {
      setBooks(await api.lore4());
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  useEffect(() => { reload(); }, []);

  useEffect(() => {
    if (!refWorldId) { setRefWorld(null); return; }
    api.libraryGet(refWorldId).then(it => setRefWorld(it.data)).catch(() => setRefWorld(null));
  }, [refWorldId]);

  const openBook = async (id: string) => {
    setBusy(true);
    setMsg('');
    try {
      const raw = await api.lore4Export(id);
      const ed = toEditable(raw as Record<string, any>);
      setEditingId(id);
      setDraft(ed);
      setReport(await api.creatorVerify('lore', ed, refWorld));
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const createNew = () => {
    const ed = toEditable({
      name: 'Lorebook mới',
      description: '',
      entries: [{ id: 'muc_1', title: 'Mục đầu tiên', kind: 'fact', content: '', activate: { on: 'mention', keys: ['từ khóa'] }, known_by: ['all'] }],
    });
    setEditingId('__new__');
    setDraft(ed);
    setReport(null);
    setMsg('');
  };

  const verifyNow = async (next: Record<string, any>) => {
    try {
      setReport(await api.creatorVerify('lore', next, refWorld));
    } catch { /* ignore */ }
  };

  const editDraft = (fn: (b: Record<string, any>) => void) => {
    if (!draft) return;
    const next = structuredClone(draft);
    fn(next);
    setDraft(next);
  };

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setMsg('');
    try {
      const r = await api.lore4SaveBook(draft, editingId && editingId !== '__new__' ? editingId : undefined);
      if (r.ok && r.books) {
        setBooks(r.books);
        if (r.book?.id) setEditingId(r.book.id);
        setMsg(`Đã lưu lorebook.${r.warnings?.length ? ' ' + r.warnings.join(' ') : ''}`);
        await verifyNow(draft);
      }
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const importFile = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    setMsg('');
    try {
      const obj = JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
      const r = await api.lore4Import(obj);
      if (r.ok && r.books) {
        setBooks(r.books);
        setMsg(`Đã nhập “${r.book?.name}”.`);
      } else {
        setMsg((r.errors || ['Lỗi nhập file']).join(' · '));
      }
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const toggleOrDelete = async (id: string, change: { enabled?: boolean; delete?: boolean }) => {
    try {
      setBooks(await api.lore4Update({ id, ...change }));
      if (change.delete && editingId === id) {
        setEditingId(null);
        setDraft(null);
      }
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  const worldChars = Object.entries((refWorld?.characters as Record<string, any>) || {}).map(([k, v]) => [`char:${k}`, v?.meta?.name || k] as [string, string]);
  const worldLocs = Object.entries((refWorld?.locations as Record<string, any>) || {}).map(([k, v]) => [`loc:${k}`, v?.name || k] as [string, string]);
  const alwaysTokens = (draft?.entries || [])
    .filter((e: any) => e.enabled !== false && e.activate?.on === 'always')
    .reduce((acc: number, e: any) => acc + Math.floor(String(e.content || '').length / 3) + 1, 0);
  const fade = reduce ? { initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0 } }
    : { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 }, exit: { opacity: 0 } };

  return (
    <AnimatePresence mode="wait" initial={false}>
      {draft ? (
        <motion.div key={`lore-ed-${editingId}`} className="st-lore-editor" {...fade} transition={{ duration: reduce ? 0.1 : 0.18 }}>
          <div className="ed-detail-head">
            <button type="button" className="ed-link" onClick={() => { setDraft(null); setEditingId(null); }}>
              Quay lại danh sách Lorebook
            </button>
            <div className="row-actions">
              <button type="button" onClick={() => verifyNow(draft)}>Kiểm tra</button>
              <button type="button" onClick={() => download(`${draft.name || 'lorebook'}.rplab-lore.json`, draft)}>
                <IconDownload size={15} /> Tải .json
              </button>
              <button type="button" className="primary" disabled={busy} onClick={save}>
                <IconCheck size={15} /> {busy ? 'Đang lưu…' : 'Lưu vào Vault'}
              </button>
            </div>
          </div>

          {msg && <p className="system-note">{msg}</p>}

          <div className="ed-grid">
            <Text label="Tên Lorebook" value={draft.name} onChange={v => editDraft(b => { b.name = v; })} />
            <Select
              label="Đối chiếu ID từ Thế giới (tùy chọn)"
              value={refWorldId}
              options={[['', '(Không đối chiếu)'], ...worlds.map(w => [w.id, w.name] as [string, string])]}
              onChange={setRefWorldId}
            />
          </div>
          <Text label="Mô tả" value={draft.description} onChange={v => editDraft(b => { b.description = v; })} />
          <p className="muted">
            Ngân sách mục luôn bật (always): ~{alwaysTokens}/1500 token · Tổng {(draft.entries || []).length} mục.
          </p>

          {report && (
            <div className="st-lore-report">
              {report.ok && !report.warnings.length && <p className="ed-issue ok">Lorebook hợp lệ.</p>}
              {report.errors.map((e, i) => <p key={`e${i}`} className="ed-issue err"><IconAlert size={15} /> {e}</p>)}
              {report.warnings.map((w, i) => <p key={`w${i}`} className="ed-issue warn"><IconAlert size={15} /> {w}</p>)}
            </div>
          )}

          {(draft.entries || []).map((e: any, idx: number) => (
            <motion.div
              key={idx}
              layout="position"
              className="ed-card"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ type: 'spring', stiffness: 420, damping: 34 }}
            >
              <div className="ed-card-head">
                <strong>{e.title || `Mục ${idx + 1}`}</strong>
                <button type="button" className="icon-btn danger" aria-label="Xóa mục" onClick={() => editDraft(b => { b.entries.splice(idx, 1); })}>
                  <IconTrash size={15} />
                </button>
              </div>
              <div className="ed-grid">
                <Text label="Tiêu đề" value={e.title} onChange={v => editDraft(b => { b.entries[idx].title = v; })} />
                <Text label="id (a-z, 0-9, _, -)" value={e.id} onChange={v => editDraft(b => { b.entries[idx].id = v; })} />
                <Select label="Loại (kind)" value={e.kind} options={KINDS} onChange={v => editDraft(b => { b.entries[idx].kind = v; })} />
                <Select label="Cách bật" value={e.activate?.on || 'mention'} options={ACTIVATIONS} onChange={v => editDraft(b => { b.entries[idx].activate.on = v; })} />
              </div>
              {(e.activate?.on || 'mention') === 'mention' && (
                <ListField label="Từ khóa (cách nhau dấu phẩy)" sep="," value={e.activate?.keys} onChange={v => editDraft(b => { b.entries[idx].activate.keys = v; })} />
              )}
              <Area label="Nội dung" rows={3} value={e.content} onChange={v => editDraft(b => { b.entries[idx].content = v; })} />
              <div className="ed-grid">
                <ListField
                  label="about (char:<id>, loc:<id>)"
                  sep=","
                  value={e.about}
                  onChange={v => editDraft(b => { b.entries[idx].about = v; })}
                />
                <ListField
                  label="known_by (ai biết; 'all' = tất cả)"
                  sep=","
                  value={e.known_by}
                  onChange={v => editDraft(b => { b.entries[idx].known_by = v; })}
                />
              </div>
              {refWorld && (worldChars.length > 0 || worldLocs.length > 0) && (
                <div className="st-quick-refs">
                  <span className="muted">Chèn nhanh vào about:</span>
                  {[...worldChars, ...worldLocs].slice(0, 12).map(([refVal, label]) => (
                    <button
                      key={refVal}
                      type="button"
                      className="st-chip-btn"
                      onClick={() => editDraft(b => {
                        const cur: string[] = b.entries[idx].about || [];
                        if (!cur.includes(refVal)) b.entries[idx].about = [...cur, refVal];
                      })}
                    >
                      + {label}
                    </button>
                  ))}
                </div>
              )}
              <details className="ed-more">
                <summary>Điều kiện kênh, nhịp cảnh & ưu tiên</summary>
                <div className="ed-grid">
                  <Select
                    label="Yêu cầu kênh"
                    value={e.activate?.require?.channel || ''}
                    options={CHANNELS}
                    onChange={v => editDraft(b => { b.entries[idx].activate.require.channel = v; })}
                  />
                  <Text label="Priority (0-100)" type="number" value={e.priority ?? 50} onChange={v => editDraft(b => { b.entries[idx].priority = +v || 50; })} />
                  <Text label="Sticky (lượt giữ)" type="number" value={e.sticky ?? 0} onChange={v => editDraft(b => { b.entries[idx].sticky = +v || 0; })} />
                  <ListField label="links (id mục kéo theo)" sep="," value={e.links} onChange={v => editDraft(b => { b.entries[idx].links = v; })} />
                </div>
                <div className="st-vibe-checks">
                  <span className="muted">Nhịp cảnh (vibe):</span>
                  {VIBES.map(vb => {
                    const list: string[] = e.activate?.require?.vibe || [];
                    const on = list.includes(vb);
                    return (
                      <button
                        key={vb}
                        type="button"
                        className={`st-chip-btn ${on ? 'on' : ''}`}
                        onClick={() => editDraft(b => {
                          const cur: string[] = b.entries[idx].activate.require.vibe || [];
                          b.entries[idx].activate.require.vibe = on ? cur.filter(x => x !== vb) : [...cur, vb];
                        })}
                      >
                        {vb}
                      </button>
                    );
                  })}
                </div>
                <Check label="Bật mục này" value={e.enabled !== false} onChange={v => editDraft(b => { b.entries[idx].enabled = v; })} />
              </details>
            </motion.div>
          ))}

          <button
            type="button"
            className="ed-add"
            onClick={() => editDraft(b => {
              b.entries.push({
                id: `muc_${b.entries.length + 1}`,
                title: 'Mục mới',
                kind: 'fact',
                content: '',
                activate: { on: 'mention', keys: [], require: { channel: '', vibe: [] } },
                about: [],
                known_by: ['all'],
                priority: 50,
                sticky: 0,
                links: [],
                enabled: true,
              });
            })}
          >
            <IconPlus size={16} /> Thêm mục lore
          </button>
        </motion.div>
      ) : (
        <motion.div key="lore-shelf" className="st-lore-shelf" {...fade} transition={{ duration: reduce ? 0.1 : 0.18 }}>
          <div className="row-actions">
            <button type="button" className="primary" onClick={createNew}><IconPlus size={16} /> Tạo Lorebook mới</button>
            <label className="st-file-btn">
              <IconUpload size={16} /> Nhập .json
              <input type="file" accept=".json,application/json" hidden onChange={e => { importFile(e.target.files?.[0]); e.target.value = ''; }} />
            </label>
          </div>
          {msg && <p className="muted">{msg}</p>}
          {!books.length && (
            <div className="empty-state">
              <div className="empty-state-icon"><IconBook size={22} /></div>
              <strong>Chưa có Lorebook nào trong vault</strong>
              <p>Tạo bộ quy tắc `rplab-lore-1` mới hoặc nhập file `.json` để dùng chung cho các phiên nhóm và 1-1.</p>
              <button type="button" className="primary" onClick={createNew}><IconPlus size={15} /> Tạo Lorebook mới</button>
            </div>
          )}
          <ul className="lb-list">
            {books.map(b => (
              <li key={b.id} className={b.enabled ? '' : 'off'}>
                <label className="lb-name">
                  <input type="checkbox" checked={b.enabled} onChange={e => toggleOrDelete(b.id, { enabled: e.target.checked })} />
                  <span>
                    <strong>{b.name}</strong>
                    <small className="muted"> · {b.entries.length} mục · {b.entries.filter(e => e.on === 'always').length} luôn bật</small>
                  </span>
                </label>
                <button type="button" onClick={() => openBook(b.id)}>Sửa</button>
                <button type="button" className="icon-btn" title="Tải .json" aria-label={`Tải ${b.name}`}
                  onClick={async () => download(`${b.name}.rplab-lore.json`, await api.lore4Export(b.id))}>
                  <IconDownload size={16} />
                </button>
                <button type="button" className="icon-btn danger" title="Xóa" aria-label={`Xóa ${b.name}`}
                  onClick={() => { if (confirm(`Xóa lorebook “${b.name}”?`)) toggleOrDelete(b.id, { delete: true }); }}>
                  <IconTrash size={16} />
                </button>
              </li>
            ))}
          </ul>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
