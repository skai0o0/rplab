import { useEffect, useState } from 'react';
import type { World } from './model';

type Base = { label: string; hint?: string };

export function Text({ label, hint, value, onChange, placeholder, max, type = 'text' }: Base & {
  value: string | number | undefined; onChange: (v: string) => void; placeholder?: string; max?: number; type?: string;
}) {
  const v = value ?? '';
  return (
    <label className="ed-field">
      <span>{label}{max ? <em className={String(v).length > max ? 'over' : ''}>{String(v).length}/{max}</em> : null}</span>
      <input type={type} value={v} placeholder={placeholder} onChange={e => onChange(e.target.value)} />
      {hint && <small>{hint}</small>}
    </label>
  );
}

export function Area({ label, hint, value, onChange, placeholder, rows = 3 }: Base & {
  value: string | undefined; onChange: (v: string) => void; placeholder?: string; rows?: number;
}) {
  return (
    <label className="ed-field">
      <span>{label}</span>
      <textarea rows={rows} value={value ?? ''} placeholder={placeholder} onChange={e => onChange(e.target.value)} />
      {hint && <small>{hint}</small>}
    </label>
  );
}

/**
 * A list edited as text: one item per line (``sep="\n"``) or comma separated.
 * Keeps its own text so blank lines and trailing commas survive while typing.
 */
export function ListField({ label, hint, value, onChange, sep = '\n', rows = 3, placeholder }: Base & {
  value: string[] | undefined; onChange: (v: string[]) => void; sep?: '\n' | ','; rows?: number; placeholder?: string;
}) {
  const join = (arr: string[] | undefined) => (arr || []).join(sep === ',' ? ', ' : '\n');
  const [text, setText] = useState(join(value));
  const outside = join(value);
  useEffect(() => {
    const mine = text.split(sep).map(x => x.trim()).filter(Boolean).join('\u0000');
    if (mine !== (value || []).join('\u0000')) setText(outside);
    // only resync when the list changed from outside (another source, not this input)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [outside]);
  const change = (t: string) => {
    setText(t);
    onChange(t.split(sep).map(x => x.trim()).filter(Boolean));
  };
  return (
    <label className="ed-field">
      <span>{label}</span>
      {sep === ',' ? <input value={text} placeholder={placeholder} onChange={e => change(e.target.value)} />
        : <textarea rows={rows} value={text} placeholder={placeholder} onChange={e => change(e.target.value)} />}
      {hint && <small>{hint}</small>}
    </label>
  );
}

export function Select({ label, hint, value, onChange, options }: Base & {
  value: string | number | undefined; onChange: (v: string) => void; options: [string, string][];
}) {
  return (
    <label className="ed-field">
      <span>{label}</span>
      <select value={String(value ?? '')} onChange={e => onChange(e.target.value)}>
        {options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select>
      {hint && <small>{hint}</small>}
    </label>
  );
}

export function Check({ label, value, onChange }: { label: string; value: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="ed-check">
      <input type="checkbox" checked={value} onChange={e => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  );
}

/** A pair two people use only when nobody else hears them: for a closeness they hide. */
export function WhenAlone({ edge, onChange }: { edge: World | null | undefined; onChange: (fn: (e: World) => void) => void }) {
  const pair = edge?.overrides?.private || {};
  const set = (part: World) => onChange(e => {
    const next = { ...pair, ...part };
    e.overrides = next.self || next.call ? { private: next } : {};
  });
  return (
    <details className="ed-more">
      <summary>Khi chỉ có hai người (tuỳ chọn)</summary>
      <p className="muted">Chỉ điền khi hai người giấu chuyện thân thiết. Để trống thì cặp ở trên dùng cho mọi lúc.</p>
      <div className="ed-grid">
        <Text label="Xưng" value={pair.self || ''} onChange={v => set({ self: v })} />
        <Text label="Gọi" value={pair.call || ''} onChange={v => set({ call: v })} />
      </div>
    </details>
  );
}
