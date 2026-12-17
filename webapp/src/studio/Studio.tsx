/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, type LibraryItem, type LibraryItemMeta, type VerifyReport } from '../api';
import { defaultCrop, loadImage, renderAvatar } from '../avatar';
import {
  IconArrowLeft, IconBook, IconChat, IconClose, IconCopy, IconDownload, IconGlobe,
  IconPlay, IconPlus, IconSearch, IconSliders, IconTrash, IconUpload, IconUser, IconWand,
} from '../components/Icons';
import { SideDrawer, useMedia } from '../components/Sidebars';
import { blankChar, blankWorld, normalize, normalizeChar, slug, type World } from '../editor/model';
import { hueOf, initials } from '../world';
import { CharEditor } from './CharEditor';
import { Inspector, type InspectorTab } from './Inspector';
import { LorebookEditor } from './LorebookEditor';
import { WorldEditor, type WorldSection } from './WorldEditor';

const STUDIO_DOCK_QUERY = '(min-width: 1100px)';

type ShelfTab = 'char' | 'world' | 'lore';

function download(obj: unknown, name: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function Studio({
  onPlayWorld,
  onPlaySingleCard,
  initialEditId,
  onClearInitialEdit,
}: {
  onPlayWorld: (pack: any, title: string) => Promise<void>;
  onPlaySingleCard?: (cardItem: LibraryItemMeta) => void;
  initialEditId?: string | null;
  onClearInitialEdit?: () => void;
}) {
  const [shelfTab, setShelfTab] = useState<ShelfTab>('char');
  const [chars, setChars] = useState<LibraryItemMeta[]>([]);
  const [worlds, setWorlds] = useState<LibraryItemMeta[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [flash, setFlash] = useState<{ text: string; error?: boolean } | null>(null);

  // Active editing state
  const [active, setActive] = useState<LibraryItem | null>(null);
  const dataRef = useRef<World>({});
  const [, setTick] = useState(0);
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [worldSec, setWorldSec] = useState<WorldSection>('general');
  const [charIdx, setCharIdx] = useState<number | null>(null);
  const [inspTab, setInspTab] = useState<InspectorTab>('verify');
  const [inspOpen, setInspOpen] = useState(false);
  const [report, setReport] = useState<VerifyReport | null>(null);
  const [playBusy, setPlayBusy] = useState(false);
  const [playWorldId, setPlayWorldId] = useState('');

  // Brief modal for AI creation straight from Shelf
  const [aiModalKind, setAiModalKind] = useState<'char' | 'world' | null>(null);
  const [aiBrief, setAiBrief] = useState('');
  const [aiDialect, setAiDialect] = useState('');
  const [aiCharCount, setAiCharCount] = useState(3);
  const [aiSelectedChars, setAiSelectedChars] = useState<string[]>([]);
  const [aiNsfw, setAiNsfw] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);
  const [aiErr, setAiErr] = useState('');
  const [aiPhase, setAiPhase] = useState('');
  const reduce = useReducedMotion();
  const wideStudio = useMedia(STUDIO_DOCK_QUERY);

  const saveTimer = useRef<number | null>(null);
  const verifyTimer = useRef<number | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const worldCharFileRef = useRef<HTMLInputElement>(null);

  const showFlash = useCallback((text: string, error = false) => {
    setFlash(text ? { text, error } : null);
  }, []);

  const openAiModal = useCallback((kind: 'char' | 'world') => {
    setAiErr('');
    setAiPhase('');
    setAiModalKind(kind);
  }, []);

  const closeAiModal = useCallback(() => {
    if (aiBusy) return;
    setAiErr('');
    setAiPhase('');
    setAiModalKind(null);
  }, [aiBusy]);

  const loadLibrary = useCallback(async () => {
    try {
      const [cList, wList] = await Promise.all([api.libraryList('char'), api.libraryList('world')]);
      setChars(cList);
      setWorlds(wList);
    } catch (e) {
      showFlash((e as Error).message, true);
    } finally {
      setLoading(false);
    }
  }, [showFlash]);

  useEffect(() => { loadLibrary(); }, [loadLibrary]);

  useEffect(() => {
    if (!flash) return;
    const t = window.setTimeout(() => setFlash(null), flash.error ? 8000 : 5500);
    return () => clearTimeout(t);
  }, [flash]);

  useEffect(() => {
    if (!aiModalKind) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !aiBusy) closeAiModal(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [aiModalKind, aiBusy, closeAiModal]);

  const runVerify = useCallback(async (kind: 'char' | 'world', payload: World) => {
    try {
      setReport(await api.creatorVerify(kind, payload));
    } catch { /* ignore */ }
  }, []);

  const openItem = useCallback(async (id: string) => {
    try {
      const item = await api.libraryGet(id);
      const norm = item.kind === 'char' ? normalizeChar(item.data) : normalize(item.data);
      dataRef.current = norm;
      setActive({ ...item, data: norm });
      setSaveState('saved');
      setWorldSec('general');
      setCharIdx(null);
      setInspTab('verify');
      setTick(v => v + 1);
      runVerify(item.kind, norm);
    } catch (e) {
      showFlash((e as Error).message, true);
    }
  }, [runVerify, showFlash]);

  useEffect(() => {
    if (initialEditId) {
      openItem(initialEditId);
      onClearInitialEdit?.();
    }
  }, [initialEditId, openItem, onClearInitialEdit]);

  const flushSave = useCallback(async (itemId: string, payload: World) => {
    saveTimer.current = null;
    setSaveState('saving');
    try {
      const saved = await api.librarySave(itemId, payload);
      setActive(cur => (cur && cur.id === itemId ? { ...cur, version: saved.version, name: saved.name, summary: saved.summary, avatar: saved.avatar } : cur));
      setSaveState('saved');
      loadLibrary();
    } catch {
      setSaveState('error');
    }
  }, [loadLibrary]);

  useEffect(() => () => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    if (verifyTimer.current) clearTimeout(verifyTimer.current);
  }, []);

  const editActive = useCallback((fn: (d: World) => void) => {
    if (!active) return;
    fn(dataRef.current);
    setTick(v => v + 1);
    setSaveState('idle');
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const id = active.id;
    const kind = active.kind;
    saveTimer.current = window.setTimeout(() => flushSave(id, dataRef.current), 650);
    if (verifyTimer.current) clearTimeout(verifyTimer.current);
    verifyTimer.current = window.setTimeout(() => runVerify(kind, dataRef.current), 500);
  }, [active, flushSave, runVerify]);

  const replaceActiveData = (next: Record<string, any>, label?: string) => {
    if (!active) return;
    const norm = active.kind === 'char' ? normalizeChar(next) : normalize(next);
    dataRef.current = norm;
    setTick(v => v + 1);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    flushSave(active.id, norm);
    runVerify(active.kind, norm);
    if (label) showFlash(label);
  };

  const createBlank = async (kind: 'char' | 'world') => {
    try {
      const data = kind === 'char' ? normalizeChar(blankChar('nhan_vat_moi', 'Nhân vật mới')) : normalize(blankWorld());
      const item = await api.libraryCreate({ kind, data });
      await loadLibrary();
      await openItem(item.id);
    } catch (e) {
      showFlash((e as Error).message, true);
    }
  };

  const cloneItem = async (id: string) => {
    try {
      const item = await api.libraryCreate({ clone_from: id });
      await loadLibrary();
      showFlash(`Đã nhân bản “${item.name}”.`);
    } catch (e) {
      showFlash((e as Error).message, true);
    }
  };

  const deleteItem = async (item: LibraryItemMeta) => {
    if (!confirm(`Xóa “${item.name}” khỏi thư viện? Các phiên đang chơi từ bản này vẫn giữ nguyên.`)) return;
    try {
      await api.libraryDelete(item.id);
      if (active?.id === item.id) setActive(null);
      await loadLibrary();
    } catch (e) {
      showFlash((e as Error).message, true);
    }
  };

  const importFiles = async (files: FileList | null) => {
    for (const f of Array.from(files || [])) {
      try {
        const buf = await f.arrayBuffer();
        const res = await api.libraryImport(buf, true);
        let item = res.item;
        if (res.kind === 'char' && res.is_png) {
          try {
            const img = await loadImage(f);
            const url = await api.uploadAvatar(await renderAvatar(img, defaultCrop(img.naturalWidth, img.naturalHeight)));
            const updated = normalizeChar(item.data);
            updated.meta.avatar = url;
            item = await api.librarySave(item.id, updated);
          } catch { /* avatar optional */ }
        }
        await loadLibrary();
        setShelfTab(res.kind);
        showFlash(`Đã nhập ${res.kind === 'char' ? 'nhân vật' : 'thế giới'} “${item.name}”.`);
        await openItem(item.id);
      } catch (e) {
        showFlash(`${f.name}: ${(e as Error).message}`, true);
      }
    }
    if (fileRef.current) fileRef.current.value = '';
  };

  const importCharIntoWorld = async (files: FileList | null) => {
    if (!active || active.kind !== 'world') return;
    for (const f of Array.from(files || [])) {
      try {
        const buf = await f.arrayBuffer();
        const res = await api.libraryImport(buf, false);
        if (res.kind !== 'char') {
          showFlash(`${f.name}: không phải file nhân vật.`, true);
          continue;
        }
        const v2 = normalizeChar(res.item.data);
        if (res.is_png) {
          try {
            const img = await loadImage(f);
            v2.meta.avatar = await api.uploadAvatar(await renderAvatar(img, defaultCrop(img.naturalWidth, img.naturalHeight)));
          } catch { /* ignore */ }
        }
        editActive(x => {
          const cid = v2.id;
          x.characters[cid] = v2;
          if (!x.cast.some((c: any) => c.char_id === cid)) {
            x.cast.push({ char_id: cid, role_in_world: v2.core?.one_liner || '', start_location: '', start_outfit: 'default', goal: '', secrets: [] });
          }
          Object.assign(x, normalize(x));
        });
        showFlash(`Đã thêm ${v2.meta?.name || v2.id} vào thế giới.`);
      } catch (e) {
        showFlash(`${f.name}: ${(e as Error).message}`, true);
      }
    }
    if (worldCharFileRef.current) worldCharFileRef.current.value = '';
  };

  const createFromSample = async (sampleKey: 'ben_nghe' | 'hoa_phuong') => {
    try {
      const sample = await api.sampleWorld(sampleKey);
      const item = await api.libraryCreate({ kind: 'world', data: normalize(sample) });
      await loadLibrary();
      setShelfTab('world');
      await openItem(item.id);
    } catch (e) {
      showFlash((e as Error).message, true);
    }
  };

  const createFromAiModal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!aiModalKind || !aiBrief.trim()) return;
    setAiBusy(true);
    setAiErr('');
    setAiPhase(aiModalKind === 'char' ? 'Đang kết nối AI tạo nhân vật…' : 'Đang kết nối AI dựng thế giới…');
    try {
      let data: Record<string, any>;
      let rep: VerifyReport;
      let cost = 0;
      let repairNote = '';
      if (aiModalKind === 'char') {
        const r = await api.creatorAssistStream(
          { action: 'draft_char', brief: aiBrief, dialect: aiDialect, nsfw: aiNsfw, prefer_model: 'logic' },
          setAiPhase,
        );
        data = r.char as Record<string, any>;
        rep = r.report as VerifyReport;
        cost = Number(r.cost || 0);
        if (r.repair_error) repairNote = ' · lượt tự sửa bỏ qua, bạn có thể xem chi tiết ở tab Kiểm';
      } else {
        const r = await api.creatorAssistStream(
          { action: 'draft_world', brief: aiBrief, char_ids: aiSelectedChars, char_count: aiCharCount, nsfw: aiNsfw, prefer_model: 'logic' },
          setAiPhase,
        );
        data = r.world as Record<string, any>;
        rep = r.report as VerifyReport;
        cost = Number(r.cost || 0);
        if (r.repair_error) repairNote = ' · lượt tự sửa bỏ qua, bạn có thể xem chi tiết ở tab Kiểm';
      }
      setAiPhase('Đang lưu vào thư viện…');
      const saved = await api.libraryCreate({ kind: aiModalKind, data });
      setAiModalKind(null);
      setAiBrief('');
      setAiErr('');
      await loadLibrary();
      setShelfTab(aiModalKind);
      await openItem(saved.id);
      showFlash(`Đã tạo bằng AI (${rep.errors.length} lỗi, ${rep.warnings.length} cảnh báo${cost ? `, $${cost.toFixed(4)}` : ''}${repairNote}).`);
    } catch (err) {
      setAiErr((err as Error).message || 'Không tạo được bằng AI.');
    } finally {
      setAiBusy(false);
      setAiPhase('');
    }
  };

  const playActiveWorld = async () => {
    if (!active || active.kind !== 'world') return;
    const errs = report?.errors || [];
    if (errs.length) {
      setInspTab('verify');
      setInspOpen(true);
      showFlash('Còn lỗi trong thế giới, hãy sửa trước khi chơi.', true);
      return;
    }
    setPlayBusy(true);
    try {
      await flushSave(active.id, dataRef.current);
      const r = await api.loadWorld(dataRef.current);
      await onPlayWorld(r.pack, dataRef.current.meta?.name || 'Thế giới mới');
    } catch (e) {
      showFlash((e as Error).message, true);
    } finally {
      setPlayBusy(false);
    }
  };

  const promoteCharToWorld = async () => {
    if (!active || active.kind !== 'char') return;
    const ch = normalizeChar(dataRef.current);
    const w = normalize(blankWorld());
    const cid = slug(ch.id || ch.meta?.name || 'nv');
    w.id = slug(`the_gioi_${ch.meta?.name || cid}`);
    w.meta.name = `Thế giới của ${ch.meta?.name || cid}`;
    w.locations = {
      cho_o: { name: 'Không gian chính', parent: null, desc: ch.scenario || `Nơi gặp gỡ cùng ${ch.meta?.name || cid}.`, tags: ['indoor', 'private_possible'], travel_min: 0, lore_ids: [] },
    };
    w.opening.user_start_location = 'cho_o';
    w.opening.narration = (ch.greetings && ch.greetings[0]) || '';
    w.characters[cid] = { ...ch, id: cid };
    w.cast = [{ char_id: cid, role_in_world: ch.core?.one_liner || '', start_location: 'cho_o', start_outfit: 'default', goal: '', secrets: [], source_card_id: active.id, source_card_version: active.version }];
    try {
      const created = await api.libraryCreate({ kind: 'world', data: w });
      await loadLibrary();
      setShelfTab('world');
      await openItem(created.id);
      showFlash('Đã tạo World mới từ Card này.');
    } catch (e) {
      showFlash((e as Error).message, true);
    }
  };

  const jumpToIssue = (at: string) => {
    if (!active || active.kind !== 'world') return;
    if (at.startsWith('char:')) {
      setWorldSec('chars');
      setCharIdx(+at.slice(5));
      setInspOpen(false);
      return;
    }
    if (['general', 'places', 'chars', 'opening', 'lore', 'rel'].includes(at)) {
      setWorldSec(at as WorldSection);
      setCharIdx(null);
      setInspOpen(false);
    }
  };

  const q = query.trim().toLowerCase();
  const filteredChars = useMemo(() => chars.filter(c => !q || `${c.name} ${c.summary} ${c.dialect || ''}`.toLowerCase().includes(q)), [chars, q]);
  const filteredWorlds = useMemo(() => worlds.filter(w => !q || `${w.name} ${w.summary} ${w.genre || ''}`.toLowerCase().includes(q)), [worlds, q]);

  const d = active ? dataRef.current : {};
  const errCount = report?.errors?.length || 0;
  const warnCount = report?.warnings?.length || 0;
  const viewAnim = reduce ? { initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0 } }
    : { initial: { opacity: 0, y: 10 }, animate: { opacity: 1, y: 0 }, exit: { opacity: 0, y: -8 } };
  const shelfFade = reduce ? { initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0 } }
    : { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 }, exit: { opacity: 0 } };

  return (
    <AnimatePresence mode="wait" initial={false}>
      {active ? (
        <motion.div key={`ed-${active.id}`} className="st-shell" {...viewAnim} transition={{ duration: reduce ? 0.12 : 0.2 }}>
          <header className="st-topbar">
            <div className="st-topbar-left">
              <button
                type="button"
                className="icon-btn"
                aria-label="Quay lại thư viện"
                onClick={async () => {
                  if (saveTimer.current) { clearTimeout(saveTimer.current); await flushSave(active.id, dataRef.current); }
                  setActive(null);
                }}
              >
                <IconArrowLeft size={18} />
              </button>
              <div className="st-topbar-title">
                <strong>{d.meta?.name || active.name}</strong>
                <span className="muted">
                  <span className={`status-dot ${saveState}`} aria-hidden />
                  v{active.version} · {saveState === 'saving' ? 'Đang lưu…' : saveState === 'saved' ? 'Đã lưu' : saveState === 'error' ? 'Lỗi lưu' : 'Chưa lưu'}
                </span>
              </div>
            </div>
            <div className="st-topbar-actions">
              <button
                type="button"
                className="st-insp-toggle"
                onClick={() => setInspOpen(v => !v)}
              >
                <IconSliders size={15} />
                <span>Engine</span>
                {errCount > 0 && <span className="ed-badge">{errCount}</span>}
                {errCount === 0 && warnCount > 0 && <span className="ed-count">{warnCount}</span>}
              </button>
              <button type="button" onClick={() => download(d, `${slug(d.meta?.name || active.slug)}.${active.kind === 'char' ? 'char-v2' : 'world-v2'}.json`)}>
                <IconDownload size={15} /> <span className="hide-sm">Tải .json</span>
              </button>
              {active.kind === 'char' ? (
                <>
                  <button type="button" onClick={promoteCharToWorld}><IconGlobe size={15} /> <span className="hide-sm">Tạo World</span></button>
                  {onPlaySingleCard && (
                    <button type="button" className="primary" onClick={async () => {
                      if (saveTimer.current) { clearTimeout(saveTimer.current); await flushSave(active.id, dataRef.current); }
                      onPlaySingleCard({ ...active, name: d.meta?.name || active.name, avatar: d.meta?.avatar || active.avatar });
                    }}>
                      <IconChat size={15} /> Chơi 1-1
                    </button>
                  )}
                </>
              ) : (
                <button type="button" className="primary" disabled={playBusy} onClick={playActiveWorld}>
                  <IconPlay size={15} /> {playBusy ? 'Đang tạo…' : 'Chơi ngay'}
                </button>
              )}
            </div>
          </header>

          <AnimatePresence>
            {flash && (
              <motion.p
                className={`system-note st-flash${flash.error ? ' error' : ''}`}
                role={flash.error ? 'alert' : 'status'}
                initial={{ opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -6 }}
                transition={{ duration: 0.16 }}
              >
                {flash.text}
              </motion.p>
            )}
          </AnimatePresence>

          <div className="st-split">
            <div className="st-main">
              {active.kind === 'char' ? (
                <CharEditor c={d} onChange={editActive} issues={report?.issues || []} standalone />
              ) : (
                <>
                  <WorldEditor
                    w={d}
                    edit={editActive}
                    section={worldSec}
                    charIdx={charIdx}
                    onNav={(s, ci) => { setWorldSec(s); setCharIdx(ci); }}
                    onImportChar={() => worldCharFileRef.current?.click()}
                    libraryChars={chars}
                    issuesList={report?.issues || []}
                  />
                  <input ref={worldCharFileRef} type="file" accept=".json,.png" multiple hidden onChange={e => importCharIntoWorld(e.target.files)} />
                </>
              )}
            </div>

            {wideStudio && (
              <div className="st-side">
                <Inspector
                  kind={active.kind}
                  data={d}
                  report={report}
                  libraryChars={chars}
                  onReplaceData={replaceActiveData}
                  onJump={jumpToIssue}
                  activeTab={inspTab}
                  onTab={setInspTab}
                />
              </div>
            )}
          </div>

          <SideDrawer side="right" open={inspOpen && !wideStudio} onClose={() => setInspOpen(false)} label="Engine Inspector">
            <Inspector
              kind={active.kind}
              data={d}
              report={report}
              libraryChars={chars}
              onReplaceData={replaceActiveData}
              onJump={jumpToIssue}
              activeTab={inspTab}
              onTab={setInspTab}
            />
          </SideDrawer>
        </motion.div>
      ) : (
        <motion.div key="st-shelf" className="panel st-shelf" {...viewAnim} transition={{ duration: reduce ? 0.12 : 0.2 }}>
          <div className="panel-head">
            <h2>Studio Tạo & Lưu</h2>
            <div className="row-actions">
              {shelfTab !== 'lore' && (
                <>
                  <button type="button" onClick={() => openAiModal(shelfTab)}><IconWand size={15} /> Tạo bằng AI</button>
                  <button type="button" onClick={() => fileRef.current?.click()}><IconUpload size={15} /> Nhập file</button>
                  <button type="button" className="primary pill-btn" onClick={() => createBlank(shelfTab)}><IconPlus size={15} /> Tạo mới</button>
                </>
              )}
            </div>
          </div>
          <input ref={fileRef} type="file" accept=".json,.png" multiple hidden onChange={e => importFiles(e.target.files)} />

          <AnimatePresence>
            {flash && (
              <motion.p
                className={`system-note${flash.error ? ' error' : ''}`}
                role={flash.error ? 'alert' : 'status'}
                initial={{ opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.16 }}
              >
                {flash.text}
              </motion.p>
            )}
          </AnimatePresence>

          <div className="st-shelf-bar">
            <div className="seg" role="tablist" aria-label="Loại tài nguyên">
              {([
                ['char', `Nhân vật (${chars.length})`, <IconUser size={15} />],
                ['world', `Thế giới (${worlds.length})`, <IconGlobe size={15} />],
                ['lore', 'Lorebook', <IconBook size={15} />],
              ] as const).map(([k, label, icon]) => (
                <button key={k} type="button" role="tab" aria-selected={shelfTab === k} className={`has-pill ${shelfTab === k ? 'on' : ''}`} onClick={() => setShelfTab(k)}>
                  {icon} <span>{label}</span>
                  {shelfTab === k && <motion.span layoutId="st-shelf-pill" className="seg-pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
                </button>
              ))}
            </div>
            {shelfTab !== 'lore' && (
              <label className="st-search">
                <IconSearch size={15} />
                <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Tìm theo tên, mô tả, phương ngữ…" />
              </label>
            )}
          </div>

          <AnimatePresence mode="wait" initial={false}>
            {shelfTab === 'char' && (
              <motion.div key="tab-char" {...shelfFade} transition={{ duration: reduce ? 0.1 : 0.16 }}>
                {loading && (
                  <div className="skel-grid" aria-label="Đang tải nhân vật">
                    {[0, 1, 2, 3].map(k => (
                      <div key={k} className="skel-card">
                        <div className="skel-row">
                          <span className="skel-circle" />
                          <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 6 }}>
                            <span className="skel-line w65" />
                            <span className="skel-line w40" />
                          </div>
                        </div>
                        <span className="skel-line w90" />
                      </div>
                    ))}
                  </div>
                )}
                {!loading && !filteredChars.length && (
                  <div className="empty-state">
                    <div className="empty-state-icon"><IconUser size={22} /></div>
                    <strong>{q ? 'Không khớp nhân vật nào' : 'Thư viện nhân vật đang trống'}</strong>
                    <p>{q ? 'Thử từ khóa khác hoặc xóa bộ lọc tìm kiếm.' : 'Tạo card char-v2 mới, để AI phác thảo theo ý tưởng, hoặc nhập .json / SillyTavern PNG.'}</p>
                    {!q && (
                      <div className="row-actions">
                        <button type="button" className="primary" onClick={() => createBlank('char')}><IconPlus size={15} /> Tạo mới</button>
                        <button type="button" onClick={() => openAiModal('char')}><IconWand size={15} /> Tạo bằng AI</button>
                      </div>
                    )}
                  </div>
                )}
                <div className="st-grid">
                  {filteredChars.map((c, idx) => (
                    <motion.article
                      key={c.id}
                      layout="position"
                      className="st-lib-card"
                      initial={reduce ? { opacity: 0 } : { opacity: 0, y: 10 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ type: 'spring', stiffness: 420, damping: 34, delay: reduce ? 0 : Math.min(idx * 0.035, 0.22) }}
                    >
                      <div className="st-lib-head">
                        {c.avatar
                          ? <img className="avatar" src={c.avatar} alt="" style={{ width: 44, height: 44 }} />
                          : <span className="avatar avatar-text" style={{ width: 44, height: 44, ['--hue' as any]: hueOf(c.slug || c.id) }}>{initials(c.name)}</span>}
                        <div className="st-lib-meta">
                          <strong>{c.name}</strong>
                          <span className="muted">
                            v{c.version}{c.dialect ? ` · ${c.dialect}` : ''}{c.greetings_count ? ` · ${c.greetings_count} mở đầu` : ''}
                          </span>
                        </div>
                      </div>
                      <p className="st-lib-desc">{c.summary || 'Chưa có mô tả một dòng.'}</p>
                      <div className="st-lib-actions">
                        <button type="button" onClick={() => openItem(c.id)}>Sửa</button>
                        {onPlaySingleCard && (
                          <button type="button" className="primary" onClick={() => onPlaySingleCard(c)}>
                            <IconChat size={14} /> Chơi 1-1
                          </button>
                        )}
                        <button type="button" className="icon-btn" title="Nhân bản" aria-label={`Nhân bản ${c.name}`} onClick={() => cloneItem(c.id)}>
                          <IconCopy size={15} />
                        </button>
                        <button type="button" className="icon-btn danger" title="Xóa" aria-label={`Xóa ${c.name}`} onClick={() => deleteItem(c)}>
                          <IconTrash size={15} />
                        </button>
                      </div>
                    </motion.article>
                  ))}
                </div>
              </motion.div>
            )}

            {shelfTab === 'world' && (
              <motion.div key="tab-world" {...shelfFade} transition={{ duration: reduce ? 0.1 : 0.16 }}>
                <div className="row-actions st-sample-row">
                  <span className="muted">Nạp mẫu vào thư viện:</span>
                  <button type="button" onClick={() => createFromSample('ben_nghe')}>Mẫu ĐH Bến Nghé</button>
                  <button type="button" onClick={() => createFromSample('hoa_phuong')}>Mẫu Hoa Phượng</button>
                </div>
                {!loading && !filteredWorlds.length && (
                  <div className="empty-state">
                    <div className="empty-state-icon"><IconGlobe size={22} /></div>
                    <strong>{q ? 'Không khớp thế giới nào' : 'Chưa có thế giới nào trong thư viện'}</strong>
                    <p>{q ? 'Thử từ khóa tìm kiếm khác.' : 'Tạo thế giới world-v2 mới, tạo nhanh từ AI hoặc nạp thử thế giới mẫu ở trên.'}</p>
                    {!q && (
                      <div className="row-actions">
                        <button type="button" className="primary" onClick={() => createBlank('world')}><IconPlus size={15} /> Tạo thế giới</button>
                        <button type="button" onClick={() => openAiModal('world')}><IconWand size={15} /> Tạo bằng AI</button>
                      </div>
                    )}
                  </div>
                )}
                <div className="st-grid">
                  {filteredWorlds.map((w, idx) => (
                    <motion.article
                      key={w.id}
                      layout="position"
                      className="st-lib-card"
                      initial={reduce ? { opacity: 0 } : { opacity: 0, y: 10 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ type: 'spring', stiffness: 420, damping: 34, delay: reduce ? 0 : Math.min(idx * 0.035, 0.22) }}
                    >
                      <div className="st-lib-head">
                        <div className="st-lib-meta">
                          <strong>{w.name}</strong>
                          <span className="muted">
                            v{w.version}{w.genre ? ` · ${w.genre}` : ''} · {w.cast_count || 0} nhân vật · {w.location_count || 0} địa điểm
                          </span>
                        </div>
                      </div>
                      {!!w.cast_avatars?.length && (
                        <div className="st-cast-strip">
                          {w.cast_avatars.map(ca => ca.avatar
                            ? <img key={ca.id} className="avatar" src={ca.avatar} alt={ca.name} title={ca.name} style={{ width: 28, height: 28 }} />
                            : <span key={ca.id} className="avatar avatar-text" title={ca.name} style={{ width: 28, height: 28, ['--hue' as any]: hueOf(ca.id) }}>{initials(ca.name)}</span>)}
                        </div>
                      )}
                      <p className="st-lib-desc">{w.summary || 'Thế giới nhập vai nhóm.'}</p>
                      <div className="st-lib-actions">
                        <button type="button" onClick={() => openItem(w.id)}>Sửa</button>
                        <button
                          type="button"
                          className="primary"
                          disabled={playWorldId === w.id}
                          onClick={async () => {
                            setPlayWorldId(w.id);
                            try {
                              const full = await api.libraryGet(w.id);
                              const loaded = await api.loadWorld(full.data);
                              await onPlayWorld(loaded.pack, w.name);
                            } catch (e) {
                              showFlash((e as Error).message, true);
                            } finally {
                              setPlayWorldId('');
                            }
                          }}
                        >
                          <IconPlay size={14} /> {playWorldId === w.id ? 'Đang mở…' : 'Chơi nhóm'}
                        </button>
                        <button type="button" className="icon-btn" title="Nhân bản" aria-label={`Nhân bản ${w.name}`} onClick={() => cloneItem(w.id)}>
                          <IconCopy size={15} />
                        </button>
                        <button type="button" className="icon-btn danger" title="Xóa" aria-label={`Xóa ${w.name}`} onClick={() => deleteItem(w)}>
                          <IconTrash size={15} />
                        </button>
                      </div>
                    </motion.article>
                  ))}
                </div>
              </motion.div>
            )}

            {shelfTab === 'lore' && (
              <motion.div key="tab-lore" {...shelfFade} transition={{ duration: reduce ? 0.1 : 0.16 }}>
                <LorebookEditor worlds={worlds} />
              </motion.div>
            )}
          </AnimatePresence>

          <AnimatePresence>
            {aiModalKind && (
              <motion.div
                className="sheet-backdrop"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                onClick={closeAiModal}
              >
                <motion.form
                  className="sheet st-ai-modal"
                  role="dialog"
                  aria-label={aiModalKind === 'char' ? 'Tạo Nhân vật bằng AI' : 'Tạo Thế giới bằng AI'}
                  onClick={e => e.stopPropagation()}
                  onSubmit={createFromAiModal}
                  initial={reduce ? { opacity: 0 } : { y: 40, opacity: 0 }}
                  animate={{ y: 0, opacity: 1 }}
                  exit={reduce ? { opacity: 0 } : { y: 40, opacity: 0 }}
                  transition={{ type: 'spring', stiffness: 420, damping: 36 }}
                >
                  <div className="sheet-head">
                    <strong>{aiModalKind === 'char' ? 'Tạo Nhân vật bằng AI' : 'Tạo Thế giới bằng AI'}</strong>
                    <button type="button" className="icon-btn" disabled={aiBusy} onClick={closeAiModal} aria-label="Đóng">
                      <IconClose size={18} />
                    </button>
                  </div>
                  <label className="field">
                    <span>Mô tả ngắn ý tưởng</span>
                    <textarea
                      rows={4}
                      value={aiBrief}
                      onChange={e => setAiBrief(e.target.value)}
                      placeholder={aiModalKind === 'char'
                        ? 'Ví dụ: Cô chủ tiệm sách cũ 25 tuổi ở Đà Lạt, nói chậm nhẹ nhàng, hay pha trà hoa cúc...'
                        : 'Ví dụ: Tiệm cà phê sách nhỏ ở Đà Lạt với 3 nhân viên, sân vườn sau nhà và gác xép...'}
                      autoFocus
                    />
                  </label>
                  <div className="ed-grid">
                    {aiModalKind === 'char' ? (
                      <label className="field">
                        <span>Phương ngữ</span>
                        <select value={aiDialect} onChange={e => setAiDialect(e.target.value)}>
                          <option value="">Tự chọn</option>
                          <option value="Nam Bộ">Nam Bộ</option>
                          <option value="Bắc Bộ">Bắc Bộ</option>
                          <option value="Trung Bộ">Trung Bộ</option>
                          <option value="Trung tính">Trung tính</option>
                        </select>
                      </label>
                    ) : (
                      <label className="field">
                        <span>Số nhân vật</span>
                        <input type="number" min={1} max={10} value={aiCharCount} onChange={e => setAiCharCount(Math.max(1, Math.min(10, +e.target.value || 3)))} />
                      </label>
                    )}
                  </div>
                  {aiModalKind === 'world' && chars.length > 0 && (
                    <details className="ed-more">
                      <summary>Dùng sẵn nhân vật từ Thư viện ({aiSelectedChars.length})</summary>
                      {chars.map(c => (
                        <label key={c.id} className="ed-check">
                          <input
                            type="checkbox"
                            checked={aiSelectedChars.includes(c.id)}
                            onChange={e => setAiSelectedChars(list => e.target.checked ? [...list, c.id] : list.filter(x => x !== c.id))}
                          />
                          <span>{c.name}</span>
                        </label>
                      ))}
                    </details>
                  )}
                  <label className="ed-check">
                    <input type="checkbox" checked={aiNsfw} onChange={e => setAiNsfw(e.target.checked)} />
                    <span>Cho phép bối cảnh lãng mạn / 18+</span>
                  </label>
                  {aiErr && <p className="error-text st-modal-err" role="alert">{aiErr}</p>}
                  <div className="row-actions">
                    <button type="submit" className="primary" disabled={aiBusy || !aiBrief.trim()}>
                      <IconWand size={15} /> {aiBusy ? (aiPhase || 'Đang tạo & kiểm tra qua Verify…') : 'Tạo & Mở chỉnh sửa'}
                    </button>
                  </div>
                </motion.form>
              </motion.div>
            )}
          </AnimatePresence>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
