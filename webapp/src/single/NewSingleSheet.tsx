/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { api, type LibraryItemMeta, type LoreBook, type Persona } from '../api';
import { defaultCrop, loadImage, renderAvatar } from '../avatar';
import { IconCheck, IconChevron, IconClose, IconPlus, IconTrash, IconUpload } from '../components/Icons';
import { hueOf, initials } from '../world';

export function NewSingleSheet({
  open,
  initialCard,
  onClose,
  onCreated,
}: {
  open: boolean;
  initialCard?: LibraryItemMeta | null;
  onClose: () => void;
  onCreated: (sessionId: string) => void;
}) {
  const [chars, setChars] = useState<LibraryItemMeta[]>([]);
  const [pickedCardId, setPickedCardId] = useState('');
  const [cardData, setCardData] = useState<Record<string, any> | null>(null);
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [personaId, setPersonaId] = useState('default');
  const [addingPersona, setAddingPersona] = useState(false);
  const [pName, setPName] = useState('');
  const [pGender, setPGender] = useState('nam');
  const [pDesc, setPDesc] = useState('');
  const [lorebooks, setLorebooks] = useState<LoreBook[]>([]);
  const [pickedLoreIds, setPickedLoreIds] = useState<string[] | null>(null);
  const [title, setTitle] = useState('');
  const [engineMode, setEngineMode] = useState<'sim_lite' | 'direct'>('sim_lite');
  const [greetingIdx, setGreetingIdx] = useState(0);
  const [pronSelf, setPronSelf] = useState('');
  const [pronCall, setPronCall] = useState('');
  const [relLevel, setRelLevel] = useState(65);
  const [saveImportToLib, setSaveImportToLib] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);
  const reduce = useReducedMotion();

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !busy) onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, busy, onClose]);

  useEffect(() => {
    if (!open) return;
    setErr('');
    setTitle('');
    setGreetingIdx(0);
    setAddingPersona(false);
    Promise.all([api.libraryList('char'), api.personas(), api.lore4()])
      .then(([cList, pList, bList]) => {
        setChars(cList);
        setPersonas(pList);
        const def = pList.find(p => p.is_default) || pList[0];
        if (def) setPersonaId(def.id);
        setLorebooks(bList);
        setPickedLoreIds(bList.filter(b => b.enabled).map(b => b.id));
      })
      .catch(e => setErr((e as Error).message));
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (initialCard) {
      setPickedCardId(initialCard.id);
      api.libraryGet(initialCard.id).then(it => {
        setCardData(it.data);
        const cp = it.data?.voice?.pronoun_defaults?.close_peer || {};
        setPronSelf(cp.self || '');
        setPronCall(cp.call || '');
      }).catch(() => setCardData(null));
    } else {
      setPickedCardId('');
      setCardData(null);
      setPronSelf('');
      setPronCall('');
    }
  }, [open, initialCard]);

  const pickCard = async (c: LibraryItemMeta) => {
    setPickedCardId(c.id);
    setGreetingIdx(0);
    try {
      const full = await api.libraryGet(c.id);
      setCardData(full.data);
      const cp = full.data?.voice?.pronoun_defaults?.close_peer || {};
      setPronSelf(cp.self || '');
      setPronCall(cp.call || '');
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const handleUpload = async (f: File | undefined) => {
    if (!f) return;
    setErr('');
    try {
      const buf = await f.arrayBuffer();
      const res = await api.libraryImport(buf, saveImportToLib);
      if (res.kind !== 'char') {
        setErr('File này là World, hãy dùng tạo phiên Nhóm.');
        return;
      }
      let nextData = res.item.data;
      if (res.is_png) {
        try {
          const img = await loadImage(f);
          const url = await api.uploadAvatar(await renderAvatar(img, defaultCrop(img.naturalWidth, img.naturalHeight)));
          nextData = { ...nextData, meta: { ...(nextData.meta || {}), avatar: url } };
          if (saveImportToLib && res.item.id) await api.librarySave(res.item.id, nextData);
        } catch { /* ignore */ }
      }
      if (saveImportToLib && res.item.id) {
        setPickedCardId(res.item.id);
        setChars(await api.libraryList('char'));
      } else {
        setPickedCardId('');
      }
      setCardData(nextData);
      const cp = nextData?.voice?.pronoun_defaults?.close_peer || {};
      setPronSelf(cp.self || '');
      setPronCall(cp.call || '');
      setGreetingIdx(0);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const saveNewPersona = async () => {
    if (!pName.trim()) return;
    try {
      const r = await api.savePersona({ name: pName.trim(), gender: pGender, persona: pDesc.trim() });
      setPersonas(r.personas);
      setPersonaId(r.persona.id);
      setAddingPersona(false);
      setPName('');
      setPDesc('');
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const create = async () => {
    if (!cardData && !pickedCardId) return;
    setBusy(true);
    setErr('');
    try {
      const p = personas.find(x => x.id === personaId) || personas[0];
      const r = await api.singleCreate({
        ...(pickedCardId ? { card_id: pickedCardId } : { card_data: cardData }),
        title: title.trim() || undefined,
        user_name: p?.name || 'Nem',
        user_gender: p?.gender || 'nam',
        user_persona: p?.persona || '',
        greeting_idx: greetingIdx,
        engine_mode: engineMode,
        pronouns: (pronSelf || pronCall) ? { self: pronSelf, call: pronCall, level: relLevel } : undefined,
        lorebook_ids: pickedLoreIds ?? undefined,
      });
      onCreated(r.session_id);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const greetings: string[] = Array.isArray(cardData?.greetings)
    ? cardData.greetings.filter((x: string) => String(x || '').trim())
    : (cardData?.first_mes ? [String(cardData.first_mes)] : []);

  return (
    <AnimatePresence>
      {open && (
        <motion.div className="sheet-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
          <motion.div
            className="sheet sg-new-sheet"
            role="dialog"
            aria-label="Tạo phiên Chat 1-1"
            onClick={e => e.stopPropagation()}
            initial={{ y: 40, opacity: 0 }}
            animate={{ y: 0, opacity: 1 }}
            exit={{ y: 40, opacity: 0 }}
            transition={{ type: 'spring', stiffness: 420, damping: 36 }}
          >
            <div className="sheet-head">
              <strong>Chat đơn nhân vật (1-1)</strong>
              <button type="button" className="icon-btn" onClick={onClose} aria-label="Đóng"><IconClose size={18} /></button>
            </div>

            <AnimatePresence mode="wait" initial={false}>
              {!cardData ? (
                <motion.div
                  key="sg-step-pick"
                  initial={reduce ? { opacity: 0 } : { opacity: 0, x: -12 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={reduce ? { opacity: 0 } : { opacity: 0, x: -12 }}
                  transition={{ duration: reduce ? 0.1 : 0.16 }}
                >
                  <p className="muted">Chọn nhân vật từ Thư viện hoặc nhập file card (.json / SillyTavern .png):</p>
                  <div className="row-actions" style={{ marginBottom: 10 }}>
                    <button type="button" className="primary" onClick={() => fileRef.current?.click()}>
                      <IconUpload size={15} /> Nhập card (.json / .png)
                    </button>
                    <label className="ed-check" style={{ margin: 0 }}>
                      <input type="checkbox" checked={saveImportToLib} onChange={e => setSaveImportToLib(e.target.checked)} />
                      <span>Lưu vào Thư viện</span>
                    </label>
                  </div>
                  <input ref={fileRef} type="file" accept=".json,.png" hidden onChange={e => handleUpload(e.target.files?.[0])} />
                  <ul className="list sg-card-pick">
                    {chars.map(c => (
                      <li key={c.id}>
                        <button type="button" onClick={() => pickCard(c)}>
                          {c.avatar
                            ? <img className="avatar" src={c.avatar} alt="" style={{ width: 36, height: 36 }} />
                            : <span className="avatar avatar-text" style={{ width: 36, height: 36, ['--hue' as any]: hueOf(c.slug || c.id) }}>{initials(c.name)}</span>}
                          <span className="ed-char-text">
                            <span className="title">{c.name}</span>
                            <span className="muted">{c.summary || c.dialect || 'Nhân vật'}</span>
                          </span>
                          <IconChevron size={16} />
                        </button>
                      </li>
                    ))}
                    {!chars.length && <p className="muted">Chưa có Card nào trong Thư viện. Hãy nhập file hoặc tạo ở tab Soạn.</p>}
                  </ul>
                </motion.div>
              ) : (
                <motion.div
                  key="sg-step-setup"
                  className="sg-setup"
                  initial={reduce ? { opacity: 0 } : { opacity: 0, x: 12 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={reduce ? { opacity: 0 } : { opacity: 0, x: 12 }}
                  transition={{ duration: reduce ? 0.1 : 0.16 }}
                >
                  <div className="sg-picked-card">
                    {cardData.meta?.avatar
                      ? <img className="avatar" src={cardData.meta.avatar} alt="" style={{ width: 42, height: 42 }} />
                      : <span className="avatar avatar-text" style={{ width: 42, height: 42, ['--hue' as any]: hueOf(cardData.id || 'nv') }}>{initials(cardData.meta?.name || 'NV')}</span>}
                    <div className="st-lib-meta">
                      <strong>{cardData.meta?.name}</strong>
                      <span className="muted">{cardData.core?.one_liner || cardData.voice?.dialect || ''}</span>
                    </div>
                    <button type="button" className="ed-link" onClick={() => { setCardData(null); setPickedCardId(''); }}>Đổi</button>
                  </div>

                  <label className="field">
                    <span>Tên phiên (để trống = tên nhân vật)</span>
                    <input value={title} onChange={e => setTitle(e.target.value)} placeholder={cardData.meta?.name || 'Chat 1-1'} />
                  </label>

                  <div className="sg-mode-pick">
                    <span>Chế độ Engine</span>
                    <div className="seg" role="tablist" aria-label="Chế độ 1-1">
                      {([
                        ['sim_lite', 'Sim-lite (giờ, nơi chốn, việc nợ)'],
                        ['direct', 'Direct (thuần nhanh ~2-4s)'],
                      ] as const).map(([m, label]) => (
                        <button key={m} type="button" role="tab" aria-selected={engineMode === m} className={`has-pill ${engineMode === m ? 'on' : ''}`} onClick={() => setEngineMode(m)}>
                          <span>{label}</span>
                          {engineMode === m && <motion.span layoutId="sg-mode-pill" className="seg-pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="sg-persona-box">
                    <div className="ed-card-head">
                      <strong>Vai của bạn (Persona)</strong>
                      <button type="button" className="ed-link" onClick={() => setAddingPersona(v => !v)}>
                        <IconPlus size={14} /> {addingPersona ? 'Đóng' : 'Thêm persona'}
                      </button>
                    </div>
                    {!addingPersona ? (
                      <div className="ed-inline">
                        <select value={personaId} onChange={e => setPersonaId(e.target.value)} style={{ flex: 1 }}>
                          {personas.map(p => (
                            <option key={p.id} value={p.id}>{p.name} ({p.gender})</option>
                          ))}
                        </select>
                        {personas.length > 1 && personaId !== 'default' && (
                          <button
                            type="button"
                            className="icon-btn danger"
                            aria-label="Xóa persona"
                            onClick={async () => {
                              const r = await api.deletePersona(personaId);
                              setPersonas(r.personas);
                              setPersonaId(r.personas[0]?.id || 'default');
                            }}
                          >
                            <IconTrash size={15} />
                          </button>
                        )}
                      </div>
                    ) : (
                      <div className="ed-card">
                        <div className="ed-grid">
                          <label className="field"><span>Tên</span><input value={pName} onChange={e => setPName(e.target.value)} /></label>
                          <label className="field">
                            <span>Giới tính</span>
                            <select value={pGender} onChange={e => setPGender(e.target.value)}>
                              <option value="nam">Nam</option>
                              <option value="nu">Nữ</option>
                              <option value="khong_ro">Không rõ</option>
                            </select>
                          </label>
                        </div>
                        <label className="field"><span>Mô tả ngắn</span><textarea rows={2} value={pDesc} onChange={e => setPDesc(e.target.value)} /></label>
                        <button type="button" className="primary" onClick={saveNewPersona} disabled={!pName.trim()}>Lưu persona</button>
                      </div>
                    )}
                  </div>

                  <div className="ed-grid ed-grid-3">
                    <label className="field"><span>Nhân vật xưng</span><input value={pronSelf} onChange={e => setPronSelf(e.target.value)} placeholder="tui / em / mình" /></label>
                    <label className="field"><span>Nhân vật gọi bạn</span><input value={pronCall} onChange={e => setPronCall(e.target.value)} placeholder="ông / anh / bạn" /></label>
                    <label className="field"><span>Mức thân (0-100)</span><input type="number" min={0} max={100} value={relLevel} onChange={e => setRelLevel(+e.target.value || 50)} /></label>
                  </div>

                  {greetings.length > 0 && (
                    <div className="sg-greeting-pick">
                      <div className="ed-card-head">
                        <strong>Lời mở đầu ({greetingIdx + 1}/{greetings.length})</strong>
                        {greetings.length > 1 && (
                          <div className="row-actions">
                            <button type="button" onClick={() => setGreetingIdx(i => (i - 1 + greetings.length) % greetings.length)}>Trước</button>
                            <button type="button" onClick={() => setGreetingIdx(i => (i + 1) % greetings.length)}>Sau</button>
                          </div>
                        )}
                      </div>
                      <AnimatePresence mode="wait" initial={false}>
                        <motion.p
                          key={greetingIdx}
                          className="sg-greeting-preview"
                          initial={{ opacity: 0 }}
                          animate={{ opacity: 1 }}
                          exit={{ opacity: 0 }}
                          transition={{ duration: 0.14 }}
                        >
                          {greetings[greetingIdx]}
                        </motion.p>
                      </AnimatePresence>
                    </div>
                  )}

                  {lorebooks.length > 0 && (
                    <details className="ed-more">
                      <summary>Lorebook bật kèm ({pickedLoreIds?.length || 0}/{lorebooks.length})</summary>
                      {lorebooks.map(b => {
                        const on = (pickedLoreIds || []).includes(b.id);
                        return (
                          <label key={b.id} className="ed-check">
                            <input
                              type="checkbox"
                              checked={on}
                              onChange={e => setPickedLoreIds(cur => {
                                const base = cur || [];
                                return e.target.checked ? [...base, b.id] : base.filter(x => x !== b.id);
                              })}
                            />
                            <span>{b.name} ({b.entries.length} mục)</span>
                          </label>
                        );
                      })}
                    </details>
                  )}

                  <div className="row-actions">
                    <button type="button" className="primary" disabled={busy} onClick={create}>
                      <IconCheck size={15} /> {busy ? 'Đang tạo phiên…' : 'Bắt đầu Chat 1-1'}
                    </button>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>

            {err && <p className="error-text" role="alert">{err}</p>}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
