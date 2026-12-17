import { useEffect, useMemo, useState } from 'react';
import { api, type PromptItem, type PromptStudio as Studio } from '../api';
import { IconRegen } from './Icons';

/** Placeholders the text must still carry ({name}); a missing one would leave the model without that value. */
function missingPlaceholders(item: PromptItem, text: string): string[] {
  return (item.placeholders || []).filter(p => !text.includes(`{${p}}`));
}

function PromptEditor({ id, item, onSaved, onError }: {
  id: string; item: PromptItem; onSaved: (s: Studio) => void; onError: (msg: string) => void;
}) {
  const [text, setText] = useState(item.text);
  const [busy, setBusy] = useState(false);
  useEffect(() => setText(item.text), [item.text]);
  const dirty = text !== item.text;
  const missing = missingPlaceholders(item, text);
  const run = async (call: () => Promise<Studio>) => {
    setBusy(true);
    onError('');
    try {
      onSaved(await call());
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ps-item">
      <div className="ps-item-head">
        <strong>{item.title}</strong>
        {item.is_custom && <em className="ps-badge">Đã chỉnh</em>}
        <code className="muted">{id}</code>
      </div>
      {item.desc && <p className="muted ps-desc">{item.desc}</p>}
      {!!item.placeholders?.length && (
        <p className="ps-vars">{item.placeholders.map(p => <code key={p} className={missing.includes(p) ? 'gone' : ''}>{`{${p}}`}</code>)}</p>
      )}
      <textarea value={text} onChange={e => setText(e.target.value)} rows={Math.min(16, Math.max(4, text.split('\n').length + Math.ceil(text.length / 80)))}
        spellCheck={false} aria-label={item.title} />
      {missing.length > 0 && <p className="error-text">Thiếu {missing.map(p => `{${p}}`).join(', ')}: model sẽ không nhận được giá trị này.</p>}
      <div className="row-actions">
        <button type="button" className="primary" disabled={!dirty || busy} onClick={() => run(() => api.savePrompts({ [id]: { text } }))}>Lưu</button>
        {dirty && <button type="button" disabled={busy} onClick={() => setText(item.text)}>Hủy sửa</button>}
        {item.is_custom && !dirty && (
          <button type="button" disabled={busy} onClick={() => run(() => api.resetPrompts([id]))}><IconRegen size={15} /> Về mặc định</button>
        )}
      </div>
    </div>
  );
}

/** Prompt Studio: the text of every prompt the engine sends, editable by the owner vault. */
export function PromptStudio() {
  const [studio, setStudio] = useState<Studio | null>(null);
  const [query, setQuery] = useState('');
  const [msg, setMsg] = useState('');
  const [confirmAll, setConfirmAll] = useState(false);
  useEffect(() => { api.prompts().then(setStudio).catch(e => setMsg((e as Error).message)); }, []);

  const byGroup = useMemo(() => {
    const q = query.trim().toLowerCase();
    const out: Record<string, [string, PromptItem][]> = {};
    for (const [id, item] of Object.entries(studio?.items || {})) {
      if (q && !`${id} ${item.title} ${item.desc || ''}`.toLowerCase().includes(q)) continue;
      (out[item.group] ||= []).push([id, item]);
    }
    return out;
  }, [studio, query]);

  if (!studio) return <p className="muted">{msg || 'Đang tải prompt…'}</p>;
  const resetAll = async () => {
    setConfirmAll(false);
    setMsg('');
    try {
      setStudio(await api.resetAllPrompts());
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  return (
    <div className="ps">
      <label className="field">
        <span>Tìm prompt</span>
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Tên, mô tả hoặc mã (vd. writer.core_rules)" />
      </label>
      {studio.groups.map(g => {
        const items = byGroup[g.id];
        if (!items?.length) return null;
        const edited = items.filter(([, it]) => it.is_custom).length;
        return (
          <details key={g.id} className="ps-group" open={!!query.trim()}>
            <summary>{g.label} <span className="muted">· {items.length} mục{edited ? ` · ${edited} đã chỉnh` : ''}</span></summary>
            {g.desc && <p className="muted ps-desc">{g.desc}</p>}
            {items.map(([id, item]) => <PromptEditor key={id} id={id} item={item} onSaved={setStudio} onError={setMsg} />)}
          </details>
        );
      })}
      {msg && <p className="error-text" role="alert">{msg}</p>}
      {studio.custom_count > 0 && (
        <div className="row-actions">
          {!confirmAll
            ? <button type="button" onClick={() => setConfirmAll(true)}>Khôi phục tất cả ({studio.custom_count})</button>
            : <>
                <span className="muted">Bỏ hết {studio.custom_count} chỗ đã chỉnh?</span>
                <button type="button" className="danger" onClick={resetAll}>Khôi phục tất cả</button>
                <button type="button" onClick={() => setConfirmAll(false)}>Thôi</button>
              </>}
        </div>
      )}
    </div>
  );
}
