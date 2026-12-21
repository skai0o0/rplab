import { useEffect, useMemo, useState } from 'react';
import { api, type PromptAssembled, type PromptItem, type PromptStudio as Studio } from '../api';
import { IconAlert, IconCheck, IconCopy, IconEye, IconLock, IconPen, IconRegen, IconTrash } from './Icons';

type Items = Studio['items'];
type Run = (call: () => Promise<Studio>) => Promise<void>;

/** Placeholders the text must still carry ({name}); a missing one would leave the model without that value. */
function missingPlaceholders(item: PromptItem, text: string): string[] {
  return (item.placeholders || []).filter(p => !text.includes(`{${p}}`));
}

/** Open the group holding a prompt, scroll to it and flash it. */
function jumpTo(key: string) {
  const el = document.getElementById(`ps-${key}`);
  if (!el) return;
  el.closest('details.ps-group')?.setAttribute('open', '');
  el.scrollIntoView({ block: 'center' });
  el.classList.add('ps-flash');
  window.setTimeout(() => el.classList.remove('ps-flash'), 1400);
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  const copy = () => {
    navigator.clipboard?.writeText(text).then(() => {
      setDone(true);
      window.setTimeout(() => setDone(false), 1500);
    }).catch(() => undefined);
  };
  return (
    <button type="button" onClick={copy}>
      {done ? <IconCheck size={15} /> : <IconCopy size={15} />} {done ? 'Đã chép' : 'Chép toàn văn'}
    </button>
  );
}

function KindBadge({ item }: { item: PromptItem }) {
  if (item.kind === 'frame') return <span className="ps-kind frame"><IconLock size={12} /> Khung khóa</span>;
  if (item.kind === 'rules') return <span className="ps-kind rules"><IconAlert size={12} /> Luật trong khung</span>;
  return null;
}

function ItemHead({ id, item }: { id: string; item: PromptItem }) {
  return (
    <div className="ps-item-head">
      <strong>{item.title}</strong>
      <KindBadge item={item} />
      {item.is_custom && <em className="ps-badge">Đã chỉnh</em>}
      <code className="muted">{id}</code>
    </div>
  );
}

function ItemLink({ id, items }: { id: string; items: Items }) {
  const it = items[id];
  return (
    <button type="button" className={`ps-chip${it?.is_custom ? ' edited' : ''}`} onClick={() => jumpTo(id)}
      title={it?.is_custom ? `${id} · đã chỉnh` : id}>
      {it?.locked && <IconLock size={11} />}{it?.title || id}
    </button>
  );
}

/** A locked frame: read in full, never edited; its slots name the rule pieces that fill it. */
function FrameView({ id, item, items }: { id: string; item: PromptItem; items: Items }) {
  const slots = Object.entries(item.slots || {});
  return (
    <div className="ps-item locked" id={`ps-${id}`}>
      <ItemHead id={id} item={item} />
      <p className="muted ps-desc">{item.desc || 'Phần cấu trúc engine đọc (vai trò, dữ liệu gửi vào, dạng JSON trả về). Khóa để không chỉnh nhầm làm vỡ hệ thống.'}</p>
      {slots.length > 0 && (
        <div className="ps-parts">
          <span className="muted">Chỗ ghép luật:</span>
          {slots.map(([slot, key]) => (
            <span key={slot} className="ps-slot"><code>{`{${slot}}`}</code> <ItemLink id={key} items={items} /></span>
          ))}
        </div>
      )}
      <details className="ps-fold">
        <summary>Xem toàn văn khung</summary>
        <pre className="ps-pre">{item.text}</pre>
      </details>
    </div>
  );
}

function PromptEditor({ id, item, items, run, busy }: {
  id: string; item: PromptItem; items: Items; run: Run; busy: boolean;
}) {
  const [text, setText] = useState(item.text);
  useEffect(() => setText(item.text), [item.text]);
  const dirty = text !== item.text;
  const missing = missingPlaceholders(item, text);
  const empty = item.kind === 'rules' && !text.trim();
  return (
    <div className="ps-item" id={`ps-${id}`}>
      <ItemHead id={id} item={item} />
      {item.desc && <p className="muted ps-desc">{item.desc}</p>}
      {item.kind === 'rules' && (
        <>
          {!!item.part_of?.length && (
            <div className="ps-parts">
              <span className="muted">Ghép vào:</span>
              {item.part_of.map(p => <span key={`${p.frame}.${p.slot}`} className="ps-slot"><ItemLink id={p.frame} items={items} /> <code>{`{${p.slot}}`}</code></span>)}
            </div>
          )}
          <p className="ps-warn">
            <IconAlert size={14} />
            <span>Phần này nằm trong một khung có cấu trúc. Chỉnh văn phong và hành vi thoải mái, nhưng giữ đúng tên trường, mã luật và giá trị mà khung nhắc tới; không để trống. Lỡ hỏng thì bấm «Về mặc định».</span>
          </p>
        </>
      )}
      {!!item.placeholders?.length && (
        <p className="ps-vars">{item.placeholders.map(p => <code key={p} className={missing.includes(p) ? 'gone' : ''}>{`{${p}}`}</code>)}</p>
      )}
      <textarea value={text} onChange={e => setText(e.target.value)} rows={Math.min(18, Math.max(4, text.split('\n').length + Math.ceil(text.length / 80)))}
        spellCheck={false} aria-label={item.title} />
      {missing.length > 0 && <p className="error-text">Thiếu {missing.map(p => `{${p}}`).join(', ')}: model sẽ không nhận được giá trị này.</p>}
      {empty && <p className="error-text">Luật trong khung không được để trống.</p>}
      <div className="row-actions">
        <button type="button" className="primary" disabled={!dirty || busy || empty} onClick={() => run(() => api.savePrompts({ [id]: { text } }))}>Lưu</button>
        {dirty && <button type="button" disabled={busy} onClick={() => setText(item.text)}>Hủy sửa</button>}
        {item.is_custom && !dirty && (
          <button type="button" disabled={busy} onClick={() => run(() => api.resetPrompts([id]))}><IconRegen size={15} /> Về mặc định</button>
        )}
      </div>
      {item.is_custom && (
        <details className="ps-fold">
          <summary>Xem bản mặc định</summary>
          <pre className="ps-pre">{item.default_text}</pre>
        </details>
      )}
    </div>
  );
}

/** One role's whole system prompt as the engine sends it now, with the pieces it is made of. */
function AssembledView({ entry, items }: { entry: PromptAssembled; items: Items }) {
  const edited = entry.uses.filter(k => items[k]?.is_custom).length;
  return (
    <details className="ps-preview">
      <summary>
        <IconEye size={15} /> {entry.title}
        <span className="muted"> · {entry.text.length.toLocaleString('vi-VN')} ký tự{edited ? ` · có ${edited} phần đã chỉnh` : ''}</span>
      </summary>
      <p className="muted ps-desc">{entry.note}</p>
      <div className="ps-parts">
        <span className="muted">Ghép từ:</span>
        {entry.uses.map(k => <ItemLink key={k} id={k} items={items} />)}
      </div>
      <div className="row-actions"><CopyButton text={entry.text} /></div>
      <pre className="ps-pre">{entry.text}</pre>
    </details>
  );
}

/** Prompt Studio: every prompt the engine sends, by AI role. Free text and rule pieces are editable by the
 * owner vault; frames are shown in full but locked; edits left on prompts the engine dropped are listed apart. */
export function PromptStudio() {
  const [studio, setStudio] = useState<Studio | null>(null);
  const [query, setQuery] = useState('');
  const [onlyEdited, setOnlyEdited] = useState(false);
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirmAll, setConfirmAll] = useState(false);
  useEffect(() => { api.prompts().then(setStudio).catch(e => setMsg((e as Error).message)); }, []);

  const run: Run = async call => {
    setBusy(true);
    setMsg('');
    try {
      setStudio(await call());
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const q = query.trim().toLowerCase();
  const byGroup = useMemo(() => {
    const out: Record<string, [string, PromptItem][]> = {};
    for (const [id, item] of Object.entries(studio?.items || {})) {
      if (onlyEdited && !item.is_custom) continue;
      if (q && !`${id} ${item.title} ${item.desc || ''} ${item.text}`.toLowerCase().includes(q)) continue;
      (out[item.group] ||= []).push([id, item]);
    }
    return out;
  }, [studio, q, onlyEdited]);
  const assembledByGroup = useMemo(() => {
    const out: Record<string, PromptAssembled[]> = {};
    for (const entry of studio?.assembled || []) {
      if (q && !`${entry.id} ${entry.title} ${entry.text}`.toLowerCase().includes(q)) continue;
      (out[entry.group] ||= []).push(entry);
    }
    return out;
  }, [studio, q]);

  if (!studio) return <p className="muted">{msg || 'Đang tải prompt…'}</p>;
  const all = Object.values(studio.items);
  const frames = all.filter(it => it.kind === 'frame').length;
  const rules = all.filter(it => it.kind === 'rules').length;
  const pending = studio.custom_count + studio.retired.length;
  const resetAll = () => {
    setConfirmAll(false);
    return run(() => api.resetAllPrompts());
  };
  return (
    <div className="ps">
      <p className="muted ps-desc">
        {all.length} mục cho {studio.groups.length} nhóm vai AI · {all.length - frames - rules} chỉnh tự do · {rules} luật trong khung · {frames} khung khóa
        {studio.custom_count ? ` · ${studio.custom_count} đã chỉnh` : ''}
      </p>
      <div className="ps-legend">
        <span><IconPen size={13} /> Chỉnh tự do</span>
        <span className="rules"><IconAlert size={13} /> Luật trong khung: chỉnh được, không để trống</span>
        <span><IconLock size={13} /> Khung khóa: chỉ xem toàn văn</span>
        <span><IconEye size={13} /> Bản ghép: đúng nguyên văn model nhận</span>
      </div>
      <label className="field">
        <span>Tìm prompt</span>
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Tên, mã (vd. logic.rules) hoặc chữ trong prompt (vd. R12)" />
      </label>
      <label className="ps-check">
        <input type="checkbox" checked={onlyEdited} onChange={e => setOnlyEdited(e.target.checked)} /> Chỉ hiện mục đã chỉnh
      </label>

      {studio.retired.length > 0 && (
        <details className="ps-retired">
          <summary><IconAlert size={15} /> {studio.retired.length} chỉnh sửa không còn tác dụng</summary>
          <p className="muted ps-desc">Các chỉnh sửa này nằm trên prompt của luồng cũ mà engine hiện tại không còn gửi, nên sửa thế nào cũng không đổi gì. Chúng vẫn nằm trong file chỉnh sửa cho tới khi bạn xoá.</p>
          {studio.retired.map(r => (
            <div key={r.key} className="ps-item">
              <div className="ps-item-head">
                <code>{r.key}</code>
                <button type="button" className="ps-chip" disabled={busy} onClick={() => run(() => api.resetPrompts([r.key]))}><IconTrash size={12} /> Xoá</button>
              </div>
              <p className="muted ps-desc">{r.note}</p>
              <details className="ps-fold">
                <summary>Xem nội dung đã chỉnh</summary>
                <pre className="ps-pre">{r.text}</pre>
              </details>
            </div>
          ))}
          {studio.retired.length > 1 && (
            <div className="row-actions">
              <button type="button" disabled={busy} onClick={() => run(() => api.resetPrompts(studio.retired.map(r => r.key)))}>
                <IconTrash size={15} /> Xoá cả {studio.retired.length}
              </button>
            </div>
          )}
        </details>
      )}

      {studio.groups.map(g => {
        const items = byGroup[g.id] || [];
        const previews = onlyEdited ? [] : assembledByGroup[g.id] || [];
        if (!items.length && !previews.length) return null;
        const edited = items.filter(([, it]) => it.is_custom).length;
        return (
          <details key={g.id} className="ps-group" open={!!q || onlyEdited}>
            <summary>
              {g.label}
              {g.model && <span className="ps-model">{g.model}</span>}
              <span className="muted"> · {items.length} mục{edited ? ` · ${edited} đã chỉnh` : ''}</span>
            </summary>
            {g.desc && <p className="muted ps-desc">{g.desc}</p>}
            {previews.length > 0 && (
              <div className="ps-previews">
                <h4>Bản ghép gửi model</h4>
                {previews.map(entry => <AssembledView key={entry.id} entry={entry} items={studio.items} />)}
              </div>
            )}
            {items.map(([id, item]) => item.locked
              ? <FrameView key={id} id={id} item={item} items={studio.items} />
              : <PromptEditor key={id} id={id} item={item} items={studio.items} run={run} busy={busy} />)}
          </details>
        );
      })}
      {msg && <p className="error-text" role="alert">{msg}</p>}
      {pending > 0 && (
        <div className="row-actions">
          {!confirmAll
            ? <button type="button" onClick={() => setConfirmAll(true)}>Khôi phục tất cả ({pending})</button>
            : <>
                <span className="muted">Bỏ hết {pending} chỗ đã chỉnh, kể cả chỉnh sửa không còn tác dụng?</span>
                <button type="button" className="danger" disabled={busy} onClick={resetAll}>Khôi phục tất cả</button>
                <button type="button" onClick={() => setConfirmAll(false)}>Thôi</button>
              </>}
        </div>
      )}
    </div>
  );
}
