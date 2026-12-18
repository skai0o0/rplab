import { useEffect, useId, useState } from 'react';
import { api, type SpendSummary } from '../api';
import { IconRegen } from './Icons';

/** Model routing for the 3-role turn (Writer, Decision, Logic) plus embeddings, saved per vault. */
type S = Record<string, any>;

const PROVIDERS: [string, string][] = [
  ['openrouter', 'OpenRouter'],
  ['venice', 'Venice AI'],
  ['agy_byom', 'agy-byom (ChatGPT Sub / Local)'],
  ['google', 'Google AI Studio'],
  ['vertex', 'Vertex AI (express, API key)'],
  ['custom', 'OpenAI-compatible (tuỳ chỉnh)'],
];
const WRITER_REASONING: [string, string][] = [
  ['off', 'Tắt'], ['auto', 'Tự động'], ['low', 'low'], ['medium', 'medium'], ['high', 'high (khuyên dùng)'], ['xhigh', 'xhigh'], ['max', 'max'],
];
const LOGIC_REASONING: [string, string][] = [
  ['off', 'Tắt'], ['auto', 'Tự động'], ['low', 'low'], ['medium', 'medium (khuyên dùng)'], ['high', 'high'], ['xhigh', 'xhigh'],
];
const DECISION_PRESETS = [
  'microsoft/microsoft-decision-1.1', 'microsoft/microsoft-decision-1', 'typesafe/jev-1.14',
  'openai/gpt-6-luna-decisions', 'google/gemini-decision-1',
];
const LOGIC_PRESETS: Record<string, string[]> = { openrouter: ['deepseek/deepseek-v4.1-flash-1214'], agy_byom: ['gpt-6-luna'] };

/** Same defaults the engine falls back to, so the form shows what actually runs. */
export function withDefaults(s: S): S {
  const exProv = s.extract_provider || 'openrouter';
  return {
    ...s,
    provider: s.provider || 'openrouter',
    reasoning: s.reasoning || 'high',
    director_model: s.director_model || 'microsoft/microsoft-decision-1',
    extract_provider: exProv,
    extract_model: s.extract_model || (exProv === 'openrouter' ? 'deepseek/deepseek-v4.1-flash-1214' : exProv === 'agy_byom' ? 'gpt-6-luna' : ''),
    extract_reasoning: s.extract_reasoning || 'medium',
    extract_max_tokens: s.extract_max_tokens || 3200,
    use_logic_llm: s.use_logic_llm !== false,
    use_director: s.use_director !== false,
    director_script: s.director_script !== false,
    world_first_mode: Boolean(s.world_first_mode),
    embed_model: s.embed_model || 'qwen/qwen3-embedding-8b',
  };
}

function ModelInput({ label, hint, value, onChange, provider, presets, baseUrl = '' }: {
  label: string; hint?: string; value: string; onChange: (v: string) => void; provider: string; presets?: string[]; baseUrl?: string;
}) {
  const listId = useId();
  const [items, setItems] = useState<{ id: string; label?: string }[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  useEffect(() => { setItems([]); setErr(''); }, [provider, baseUrl]);
  const load = async () => {
    setLoading(true);
    setErr('');
    try {
      setItems(await api.models(provider, provider === 'custom' ? baseUrl : ''));
    } catch (e) {
      setErr('Không tải được danh sách: ' + (e as Error).message);
    } finally {
      setLoading(false);
    }
  };
  const options = items.length ? items : (presets || []).map(id => ({ id, label: id }));
  return (
    <label className="field">
      <span>{label}</span>
      <span className="ms-row">
        <input value={value} list={listId} onChange={e => onChange(e.target.value)} spellCheck={false} autoComplete="off" />
        {provider !== 'none' && (provider !== 'custom' || baseUrl.trim() !== '') && (
          <button type="button" className="icon-btn" onClick={load} disabled={loading} title="Tải danh sách model" aria-label="Tải danh sách model">
            <IconRegen size={16} />
          </button>
        )}
      </span>
      <datalist id={listId}>{options.map(o => <option key={o.id} value={o.id} label={o.label || o.id} />)}</datalist>
      {hint && <small className="muted">{hint}</small>}
      {err && <small className="ms-err">{err}</small>}
    </label>
  );
}

function Select({ label, value, options, onChange }: { label: string; value: string; options: [string, string][]; onChange: (v: string) => void }) {
  return (
    <label className="field">
      <span>{label}</span>
      <select value={value} onChange={e => onChange(e.target.value)}>
        {options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select>
    </label>
  );
}

function Text({ label, value, onChange, type = 'text', placeholder }: {
  label: string; value: string; onChange: (v: string) => void; type?: string; placeholder?: string;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {/* new-password: browsers would otherwise fill the saved vault key into a key field. */}
      <input type={type} value={value} placeholder={placeholder} autoComplete={type === 'password' ? 'new-password' : 'off'} spellCheck={false} onChange={e => onChange(e.target.value)} />
    </label>
  );
}

const PURPOSE: Record<string, string> = {
  writer: 'Writer', logic: 'Logic', decision: 'Decision', sensor: 'Vị trí', embed: 'Embedding', extract: 'Trích JSON',
  memory_atoms: 'Ký ức nền', scene_summary: 'Tóm tắt cảnh', summary: 'Tóm tắt', judge: 'Chấm',
  creator: 'Soạn thảo', playground: 'Test LLM',
};
const usd = (v: number) => '$' + (Number(v) || 0).toFixed(4);

/** Money actually spent by this vault's model calls (server ledger: every call, retries and stops included). */
function SpendCard() {
  const [data, setData] = useState<{ today: SpendSummary; week: SpendSummary } | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => { api.spend().then(setData).catch(e => setErr((e as Error).message)); }, []);
  if (err) return <p className="muted">Chi phí: {err}</p>;
  if (!data) return null;
  const rows = data.week.by_purpose;
  return (
    <>
      <h3>Chi phí</h3>
      <p className="muted">Hôm nay {usd(data.today.total.cost)} · {data.today.total.calls} lượt gọi — 7 ngày {usd(data.week.total.cost)}</p>
      {rows.length > 0 && (
        <table className="dbg-tbl">
          <tbody>
            {rows.map(r => (
              <tr key={r.name || '-'}>
                <th>{PURPOSE[r.name || ''] || r.name || '—'}</th>
                <td>{usd(r.cost)}</td>
                <td>{r.calls} lượt{r.failed ? ` (${r.failed} hỏng/dừng)` : ''}</td>
                <td>{r.prompt_tokens ? `cache ${Math.round((r.cached_tokens / r.prompt_tokens) * 100)}%` : ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function ModelSettings({ onSaved }: { onSaved: (settings: S) => void }) {
  const [saved, setSaved] = useState<S | null>(null);
  const [form, setForm] = useState<S>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    api.settings()
      .then(r => { const d = (r.data as S) || {}; setSaved(d); setForm(withDefaults(d)); })
      .catch(e => setMsg((e as Error).message));
  }, []);

  if (!saved) return <p className="muted">{msg || 'Đang tải cài đặt…'}</p>;

  const set = (k: string) => (v: unknown) => { setForm(f => ({ ...f, [k]: v })); setMsg(''); };
  const dirty = JSON.stringify(withDefaults(saved)) !== JSON.stringify(form);
  const save = async () => {
    setBusy(true);
    setMsg('');
    try {
      // The legacy page stores every option in this one row: keep what this form does not show.
      const fresh = ((await api.settings()).data as S) || saved;
      const next = { ...saved, ...fresh, ...form, extract_max_tokens: Math.max(900, Math.min(16000, Number(form.extract_max_tokens) || 3200)) };
      await api.saveSettings(next);
      setSaved(next);
      setForm(withDefaults(next));
      onSaved(next);
      setMsg('Đã lưu. Lượt tiếp theo dùng model mới.');
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const exProv = form.extract_provider;
  return (
    <div className="ms">
      <SpendCard />
      <h3>Writer (viết lời nhân vật)</h3>
      <Select label="Nhà cung cấp" value={form.provider} options={PROVIDERS} onChange={set('provider')} />
      {form.provider === 'custom' && (
        <Text label="Base URL" value={form.base_url || ''} onChange={set('base_url')} placeholder="https://api.example.com/v1" />
      )}
      <ModelInput label="Model" value={form.model || ''} onChange={set('model')} provider={form.provider} baseUrl={form.base_url || ''}
        hint={form.provider === 'venice' ? 'Endpoint: https://api.venice.ai/api/v1 (lưu VENICE_API_KEY trong mục Vault bên dưới).'
          : form.provider === 'custom' ? 'Server bất kỳ nói chuẩn OpenAI (llama.cpp, vLLM, LM Studio…). Lưu API key ở ô OpenAI-compatible trong mục Vault bên dưới.' : undefined} />
      {form.provider === 'openrouter' && (
        <Text label="Provider OpenRouter (tuỳ chọn)" value={form.or_providers || ''} onChange={set('or_providers')} placeholder="Tự động, ví dụ inferact-vllm" />
      )}
      <Select label="Reasoning" value={form.reasoning} options={WRITER_REASONING} onChange={set('reasoning')} />

      <h3>Decision (nội tâm từng NPC, nhịp cảnh)</h3>
      <ModelInput label="Model Decision" value={form.director_model} onChange={set('director_model')} provider="openrouter_decisions"
        presets={DECISION_PRESETS} hint="Gọi qua OpenRouter." />

      <h3>Logic · đạo diễn (phân tích tin nhắn, dựng cảnh)</h3>
      <label className="ed-check">
        <input type="checkbox" checked={form.use_logic_llm} onChange={e => set('use_logic_llm')(e.target.checked)} />
        Bật Logic LLM (tắt thì dùng luật dự phòng)
      </label>
      <label className="ed-check">
        <input type="checkbox" checked={form.use_director} disabled={!form.use_logic_llm} onChange={e => set('use_director')(e.target.checked)} />
        Logic kiêm đạo diễn: thế giới tự đổi (người tới, người đi, tâm trạng, quan hệ, sự kiện quanh cảnh)
      </label>
      <label className="ed-check">
        <input type="checkbox" checked={form.director_script} disabled={!form.use_logic_llm || !form.use_director} onChange={e => set('director_script')(e.target.checked)} />
        Sinh kịch bản: một lượt có nhiều nhịp nối nhau (gọi điện, chuyển cảnh, một người nói nhiều lần). Tắt thì engine tự chọn ai đáp như cũ, Logic nhanh và rẻ hơn
      </label>
      <label className="ed-check">
        <input type="checkbox" checked={Boolean(form.world_first_mode)} onChange={e => set('world_first_mode')(e.target.checked)} />
        Ưu tiên trật tự thế giới (World-First): tắt bẻ hướng theo đánh giá 1–5 sao để thế giới vận hành khách quan theo luật
      </label>
      <Select label="Nhà cung cấp" value={exProv} options={PROVIDERS} onChange={v => { set('extract_provider')(v); set('extract_model')(LOGIC_PRESETS[v]?.[0] || ''); }} />
      {exProv === 'custom' && (
        <>
          <Text label="Base URL Logic" value={form.extract_base_url || ''} onChange={set('extract_base_url')}
            placeholder={form.provider === 'custom' ? 'Để trống = dùng Base URL của Writer' : 'https://api.example.com/v1'} />
          {/* Keys live only in the vault: a server of its own takes LOGIC_API_KEY, the Writer's server the custom key. */}
          {(form.extract_base_url || '').trim() !== '' && (
            <p className="muted">Key của server Logic này lưu ở ô "Server Logic riêng" trong mục Vault bên dưới. Để trống thì dùng key OpenAI-compatible.</p>
          )}
        </>
      )}
      <ModelInput label="Model Logic" value={form.extract_model} onChange={set('extract_model')} provider={exProv} presets={LOGIC_PRESETS[exProv]}
        baseUrl={form.extract_base_url || (form.provider === 'custom' ? form.base_url || '' : '')}
        hint={exProv === 'agy_byom' ? 'Đi qua gateway agy-byom nên không hiện trong log OpenRouter.'
          : exProv === 'custom' && !form.extract_model ? 'Để trống = dùng model của Writer.' : undefined} />
      <div className="ms-two">
        <Select label="Reasoning Logic" value={form.extract_reasoning} options={LOGIC_REASONING} onChange={set('extract_reasoning')} />
        <Text label="Max tokens Logic" type="number" value={String(form.extract_max_tokens)} onChange={set('extract_max_tokens')} />
      </div>

      <h3>Embedding (tìm ký ức)</h3>
      <ModelInput label="Model embedding" value={form.embed_model} onChange={set('embed_model')} provider="none"
        presets={['qwen/qwen3-embedding-8b']} hint="Gọi qua OpenRouter." />

      <div className="row-actions">
        <button type="button" className="primary" onClick={save} disabled={busy || !dirty}>{busy ? 'Đang lưu…' : 'Lưu model'}</button>
        {dirty && <button type="button" onClick={() => { setForm(withDefaults(saved)); setMsg(''); }}>Hoàn tác</button>}
      </div>
      {msg && <p className="muted">{msg}</p>}
    </div>
  );
}
