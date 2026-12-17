/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { api, streamSse, type PlaygroundChat, type PlaygroundConfig, type PlaygroundState } from '../api';
import {
  IconAlert, IconCheck, IconClose, IconCode, IconCopy, IconFlask, IconPen, IconPlus, IconRegen, IconSend, IconSliders, IconStop, IconTrash,
} from '../components/Icons';
import { SideDrawer, useMedia } from '../components/Sidebars';

const PG_DOCK_QUERY = '(min-width: 1050px)';
const BUBBLE_SPRING = { type: 'spring' as const, stiffness: 520, damping: 38, mass: 0.7 };

const PROVIDERS: [string, string][] = [
  ['openrouter', 'OpenRouter'],
  ['venice', 'Venice AI'],
  ['agy_byom', 'agy-byom'],
  ['google', 'Google AI Studio'],
  ['vertex', 'Vertex AI'],
  ['custom', 'OpenAI-compatible (tuỳ chỉnh)'],
];
const REASONING: [string, string][] = [
  ['off', 'Tắt'], ['auto', 'Tự động'], ['low', 'low'], ['medium', 'medium'], ['high', 'high'], ['xhigh', 'xhigh'], ['max', 'max'],
];

const estTokens = (s: string) => (s ? Math.floor(s.length / 3) + 1 : 0);

export function Playground({ onGroupSettingsUpdated }: { onGroupSettingsUpdated?: (s: Record<string, any>) => void }) {
  const [pg, setPg] = useState<PlaygroundState | null>(null);
  const [activeChatId, setActiveChatId] = useState('pg_default');
  const [sysOpen, setSysOpen] = useState(true);
  const [cfgOpen, setCfgOpen] = useState(false);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [liveMsg, setLiveMsg] = useState<{ content: string; reasoning: string } | null>(null);
  const [err, setErr] = useState('');
  const [msgNote, setMsgNote] = useState('');
  const [editingMsgId, setEditingMsgId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState('');
  const [renamingChat, setRenamingChat] = useState(false);
  const [chatTitle, setChatTitle] = useState('');
  const [presetName, setPresetName] = useState('');
  const [rawModal, setRawModal] = useState<{ request?: any; telemetry?: any } | null>(null);
  const [models, setModels] = useState<{ id: string; label?: string }[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const reduce = useReducedMotion();
  const widePg = useMedia(PG_DOCK_QUERY);

  const listId = useId();
  const saveTimer = useRef<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.playgroundGet()
      .then(st => {
        setPg(st);
        if (st.chats[0]?.id) setActiveChatId(st.chats[0].id);
      })
      .catch(e => setErr((e as Error).message));
  }, []);

  useEffect(() => {
    if (!rawModal) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setRawModal(null); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rawModal]);

  const persist = (next: PlaygroundState) => {
    setPg(next);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(() => {
      api.playgroundSave(next).catch(() => undefined);
    }, 500);
  };

  useEffect(() => () => { if (saveTimer.current) clearTimeout(saveTimer.current); }, []);

  const activeChat: PlaygroundChat | null = useMemo(() => {
    if (!pg) return null;
    return pg.chats.find(c => c.id === activeChatId) || pg.chats[0] || null;
  }, [pg, activeChatId]);

  const updateConfig = (patch: Partial<PlaygroundConfig>) => {
    if (!pg) return;
    persist({ ...pg, config: { ...pg.config, ...patch } });
  };

  const updateChat = (fn: (c: PlaygroundChat) => PlaygroundChat) => {
    if (!pg || !activeChat) return;
    persist({
      ...pg,
      chats: pg.chats.map(c => (c.id === activeChat.id ? fn({ ...c, updated_at: Date.now() / 1000 }) : c)),
    });
  };

  const fetchModels = async () => {
    if (!pg) return;
    setModelsLoading(true);
    setErr('');
    try {
      setModels(await api.models(pg.config.provider, pg.config.provider === 'custom' ? pg.config.base_url : ''));
    } catch (e) {
      setErr('Không tải được danh sách model: ' + (e as Error).message);
    } finally {
      setModelsLoading(false);
    }
  };

  const applyAsMainWriter = async () => {
    if (!pg) return;
    if (!confirm(`Đặt "${pg.config.model || pg.config.provider}" làm model Writer chính cho các phiên RP?`)) return;
    try {
      const cur = ((await api.settings()).data as Record<string, any>) || {};
      const next = {
        ...cur,
        provider: pg.config.provider,
        model: pg.config.model,
        base_url: pg.config.base_url,
        reasoning: pg.config.reasoning,
        or_providers: pg.config.or_providers,
        or_quant: pg.config.or_quant,
        or_fallbacks: pg.config.or_fallbacks,
      };
      await api.saveSettings(next);
      onGroupSettingsUpdated?.(next);
      setMsgNote('Đã áp dụng cấu hình này cho Writer chính.');
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const runCompletion = async (chatSnapshot: PlaygroundChat) => {
    if (!pg || streaming) return;
    setStreaming(true);
    setErr('');
    setLiveMsg({ content: '', reasoning: '' });
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    let content = '';
    let reasoning = '';
    let reqInfo: { url: string; body: unknown } | undefined;
    let telemetry: Record<string, any> | undefined;
    let notices: string[] = [];

    try {
      await streamSse(
        '/v4/playground/chat',
        {
          system_prompt: chatSnapshot.system_prompt,
          messages: chatSnapshot.messages.map(m => ({ role: m.role, content: m.content })),
          config: pg.config,
        },
        ev => {
          if (ev.type === 'request') reqInfo = { url: ev.url, body: ev.body };
          else if (ev.type === 'reasoning') {
            reasoning += ev.text || '';
            setLiveMsg({ content, reasoning });
          } else if (ev.type === 'content') {
            content += ev.text || '';
            setLiveMsg({ content, reasoning });
          } else if (ev.type === 'notice' && ev.text) {
            notices = [...notices, String(ev.text)];
          } else if (ev.type === 'usage') {
            telemetry = { ...ev, notices };
          } else if (ev.type === 'error') {
            setErr(ev.text || 'Lỗi gọi model.');
          }
        },
        { signal: ctrl.signal },
      );
      if (content || reasoning) {
        const assistantMsg = {
          id: `m_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`,
          role: 'assistant' as const,
          content,
          ...(reasoning ? { reasoning } : {}),
          ...(telemetry ? { telemetry } : {}),
          ...(reqInfo ? { request: reqInfo } : {}),
        };
        const updated: PlaygroundChat = {
          ...chatSnapshot,
          messages: [...chatSnapshot.messages, assistantMsg],
          updated_at: Date.now() / 1000,
        };
        persist({ ...pg, chats: pg.chats.map(c => (c.id === updated.id ? updated : c)) });
      }
    } catch (e) {
      if ((e as Error).name !== 'AbortError') setErr((e as Error).message);
    } finally {
      setStreaming(false);
      setLiveMsg(null);
      abortRef.current = null;
      requestAnimationFrame(() => {
        scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
      });
    }
  };

  const sendUser = async () => {
    if (!activeChat || !input.trim() || streaming) return;
    const nextChat: PlaygroundChat = {
      ...activeChat,
      messages: [
        ...activeChat.messages,
        { id: `m_${Date.now()}`, role: 'user', content: input.trim() },
      ],
      updated_at: Date.now() / 1000,
    };
    setInput('');
    persist({ ...pg!, chats: pg!.chats.map(c => (c.id === nextChat.id ? nextChat : c)) });
    await runCompletion(nextChat);
  };

  const insertPrefill = () => {
    if (!activeChat || streaming) return;
    const mid = `m_${Date.now()}`;
    updateChat(c => ({
      ...c,
      messages: [...c.messages, { id: mid, role: 'assistant', content: 'Tin nhắn mẫu (sửa nội dung này)…' }],
    }));
    setEditingMsgId(mid);
    setEditingText('Tin nhắn mẫu (sửa nội dung này)…');
  };

  const regenLast = async () => {
    if (!activeChat || streaming || !activeChat.messages.length) return;
    const last = activeChat.messages[activeChat.messages.length - 1];
    const trimmed = last.role === 'assistant' ? activeChat.messages.slice(0, -1) : activeChat.messages;
    const nextChat = { ...activeChat, messages: trimmed };
    persist({ ...pg!, chats: pg!.chats.map(c => (c.id === nextChat.id ? nextChat : c)) });
    await runCompletion(nextChat);
  };

  if (!pg || !activeChat) {
    return (
      <div className="panel" style={{ maxWidth: 820 }}>
        {err ? (
          <p className="error-text" role="alert">{err}</p>
        ) : (
          <div className="skel-card" aria-label="Đang mở Playground">
            <span className="skel-line w40" />
            <span className="skel-line w90" />
            <span className="skel-line w65" />
          </div>
        )}
      </div>
    );
  }

  const cfg = pg.config;
  const sysTokens = estTokens(activeChat.system_prompt);
  let assistantIndex = 0;

  const configPanel = (
    <aside className="pg-cfg" style={!widePg ? { padding: 14 } : undefined}>
      <div className="pg-cfg-head">
        <h3>Cấu hình Model Test</h3>
        {cfgOpen && !widePg && <button type="button" className="icon-btn" onClick={() => setCfgOpen(false)} aria-label="Đóng"><IconClose size={18} /></button>}
      </div>
      <p className="muted">Tách biệt với cài đặt chơi RP thật.</p>
      <label className="ed-field">
        <span>Nhà cung cấp</span>
        <select value={cfg.provider} onChange={e => { updateConfig({ provider: e.target.value }); setModels([]); }}>
          {PROVIDERS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
      </label>
      {cfg.provider === 'custom' && (
        <label className="ed-field">
          <span>Base URL</span>
          <input value={cfg.base_url} onChange={e => updateConfig({ base_url: e.target.value })} placeholder="https://host/v1" />
        </label>
      )}
      <label className="ed-field">
        <span>Model</span>
        <div className="ms-row">
          <input list={listId} value={cfg.model} onChange={e => updateConfig({ model: e.target.value })} placeholder="vd: google/gemma-4-31b-it" spellCheck={false} />
          <button type="button" className="icon-btn" onClick={fetchModels} disabled={modelsLoading} title="Tải danh sách model" aria-label="Tải danh sách model">
            <IconRegen size={16} />
          </button>
        </div>
        <datalist id={listId}>{models.map(m => <option key={m.id} value={m.id} label={m.label || m.id} />)}</datalist>
      </label>

      <div className="ed-grid ed-grid-3">
        <label className="ed-field">
          <span>Temp</span>
          <input type="number" step={0.05} min={0} max={2} value={cfg.temperature} onChange={e => updateConfig({ temperature: +e.target.value })} />
        </label>
        <label className="ed-field">
          <span>Top-p</span>
          <input type="number" step={0.05} min={0} max={1} value={cfg.top_p} onChange={e => updateConfig({ top_p: +e.target.value })} />
        </label>
        <label className="ed-field">
          <span>Max tok</span>
          <input type="number" step={128} min={64} max={32768} value={cfg.max_tokens} onChange={e => updateConfig({ max_tokens: +e.target.value || 1024 })} />
        </label>
      </div>

      <div className="ed-grid">
        <label className="ed-field">
          <span>Reasoning</span>
          <select value={cfg.reasoning} onChange={e => updateConfig({ reasoning: e.target.value })}>
            {REASONING.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
        </label>
        <label className="ed-check" style={{ alignSelf: 'end' }}>
          <input type="checkbox" checked={cfg.json_mode} onChange={e => updateConfig({ json_mode: e.target.checked })} />
          <span>JSON mode</span>
        </label>
      </div>

      {cfg.provider === 'openrouter' && (
        <details className="ed-more" open={!!(cfg.or_providers || cfg.or_quant)}>
          <summary>Tùy chọn OpenRouter</summary>
          <label className="ed-field">
            <span>or_providers</span>
            <input value={cfg.or_providers} onChange={e => updateConfig({ or_providers: e.target.value })} placeholder="inferact-vllm" />
          </label>
          <label className="ed-field">
            <span>or_quant</span>
            <input value={cfg.or_quant} onChange={e => updateConfig({ or_quant: e.target.value })} placeholder="fp8, bf16" />
          </label>
          <label className="ed-check">
            <input type="checkbox" checked={cfg.or_fallbacks} onChange={e => updateConfig({ or_fallbacks: e.target.checked })} />
            <span>allow_fallbacks</span>
          </label>
        </details>
      )}

      {cfg.provider === 'venice' && (
        <details className="ed-more" open>
          <summary>Tùy chọn Venice</summary>
          <label className="ed-field">
            <span>prompt_cache_key</span>
            <input value={cfg.venice_cache_key} onChange={e => updateConfig({ venice_cache_key: e.target.value })} placeholder="rplab-pg-test" />
          </label>
          <label className="ed-check">
            <input type="checkbox" checked={cfg.include_venice_system_prompt} onChange={e => updateConfig({ include_venice_system_prompt: e.target.checked })} />
            <span>include_venice_system_prompt</span>
          </label>
        </details>
      )}

      <div className="row-actions">
        <button type="button" onClick={applyAsMainWriter}>
          <IconCheck size={14} /> Áp dụng làm Writer chính
        </button>
      </div>
      {msgNote && <p className="muted">{msgNote}</p>}
    </aside>
  );

  return (
    <div className="pg-shell">
      <div className="pg-main">
        <header className="pg-top">
          <div className="pg-chats">
            {!renamingChat ? (
              <select value={activeChat.id} onChange={e => setActiveChatId(e.target.value)} aria-label="Phiên test LLM">
                {pg.chats.map(c => <option key={c.id} value={c.id}>{c.title}</option>)}
              </select>
            ) : (
              <form className="ed-inline" onSubmit={e => {
                e.preventDefault();
                if (chatTitle.trim()) updateChat(c => ({ ...c, title: chatTitle.trim() }));
                setRenamingChat(false);
              }}>
                <input value={chatTitle} onChange={e => setChatTitle(e.target.value)} autoFocus />
                <button type="submit" className="primary">Lưu</button>
              </form>
            )}
            <button type="button" className="icon-btn" title="Đổi tên" aria-label="Đổi tên phiên test"
              onClick={() => { setChatTitle(activeChat.title); setRenamingChat(v => !v); }}>
              <IconPen size={15} />
            </button>
            <button type="button" className="icon-btn" title="Phiên test mới" aria-label="Phiên test mới"
              onClick={() => {
                const nid = `pg_${Date.now()}`;
                const nextChat: PlaygroundChat = { id: nid, title: `Phiên test #${pg.chats.length + 1}`, system_prompt: activeChat.system_prompt, messages: [], updated_at: Date.now() / 1000 };
                persist({ ...pg, chats: [nextChat, ...pg.chats] });
                setActiveChatId(nid);
              }}>
              <IconPlus size={16} />
            </button>
            {pg.chats.length > 1 && (
              <button type="button" className="icon-btn danger" title="Xóa phiên test" aria-label="Xóa phiên test"
                onClick={() => {
                  if (!confirm(`Xóa “${activeChat.title}”?`)) return;
                  const rest = pg.chats.filter(c => c.id !== activeChat.id);
                  persist({ ...pg, chats: rest });
                  setActiveChatId(rest[0].id);
                }}>
                <IconTrash size={15} />
              </button>
            )}
          </div>
          <button type="button" className="pg-cfg-btn" onClick={() => setCfgOpen(v => !v)}>
            <IconSliders size={15} /> <span>{cfg.model || cfg.provider}</span>
          </button>
        </header>

        <section className="pg-sys">
          <div className="pg-sys-head">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <button type="button" className="ed-link" onClick={() => setSysOpen(v => !v)}>
                {sysOpen ? 'Ẩn System Prompt' : 'Hiện System Prompt'}
              </button>
              <span className="pg-sys-tok">{activeChat.system_prompt.length} ký tự · ~{sysTokens} tok</span>
            </div>
            <div className="pg-presets">
              <select
                value=""
                aria-label="Nạp preset System Prompt"
                onChange={e => {
                  const p = pg.presets.find(x => x.id === e.target.value);
                  if (p) updateChat(c => ({ ...c, system_prompt: p.system_prompt }));
                }}
              >
                <option value="">Nạp preset…</option>
                {pg.presets.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
              <input
                value={presetName}
                onChange={e => setPresetName(e.target.value)}
                placeholder="Tên preset mới…"
                aria-label="Tên preset mới"
              />
              <button
                type="button"
                disabled={!presetName.trim()}
                onClick={() => {
                  const pid = `pre_${Date.now()}`;
                  persist({ ...pg, presets: [...pg.presets, { id: pid, name: presetName.trim(), system_prompt: activeChat.system_prompt }] });
                  setPresetName('');
                }}
              >
                Lưu
              </button>
            </div>
          </div>
          <AnimatePresence initial={false}>
            {sysOpen && (
              <motion.div
                initial={reduce ? { opacity: 0 } : { opacity: 0, height: 0 }}
                animate={{ opacity: 1, height: 'auto' }}
                exit={reduce ? { opacity: 0 } : { opacity: 0, height: 0 }}
                transition={{ duration: 0.18, ease: [0.2, 0.8, 0.2, 1] }}
                style={{ overflow: 'hidden' }}
              >
                <textarea
                  className="pg-sys-box"
                  rows={4}
                  value={activeChat.system_prompt}
                  onChange={e => updateChat(c => ({ ...c, system_prompt: e.target.value }))}
                  placeholder="Nhập System Prompt tại đây…"
                />
              </motion.div>
            )}
          </AnimatePresence>
        </section>

        <div className="pg-msgs" ref={scrollRef}>
          <div className="pg-msgs-inner">
            {!activeChat.messages.length && !liveMsg && (
              <div className="empty-state">
                <div className="empty-state-icon"><IconFlask size={22} /></div>
                <strong>Phòng thí nghiệm System Prompt</strong>
                <p>Gửi tin nhắn hoặc chèn Assistant Prefill để đo TTFT, tok/s, tỷ lệ prompt cache và kiểm tra raw JSON payload.</p>
              </div>
            )}
            {activeChat.messages.map((m, idx) => {
              const isAss = m.role === 'assistant';
              if (isAss) assistantIndex += 1;
              const tel = m.telemetry;
              const pt = Number(tel?.prompt_tokens || 0);
              const ct = Number(tel?.cached_tokens || 0);
              const cachePct = pt > 0 ? Math.round((ct / pt) * 100) : null;
              const cacheZeroWarn = isAss && assistantIndex >= 2 && pt > 200 && ct === 0;

              return (
                <motion.div
                  key={m.id}
                  className={`pg-msg ${m.role}`}
                  initial={reduce ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.985 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={reduce ? { duration: 0.12 } : BUBBLE_SPRING}
                >
                  <div className="pg-msg-head">
                    <strong>{m.role === 'user' ? 'User' : 'Assistant'}</strong>
                    <div className="pg-msg-actions">
                      <button
                        type="button"
                        className="icon-btn"
                        title="Sao chép"
                        aria-label="Sao chép"
                        onClick={() => navigator.clipboard?.writeText(m.content || '')}
                      >
                        <IconCopy size={14} />
                      </button>
                      <button type="button" className="icon-btn" title="Sửa tin" aria-label="Sửa tin" onClick={() => { setEditingMsgId(m.id); setEditingText(m.content); }}>
                        <IconPen size={14} />
                      </button>
                      {idx === activeChat.messages.length - 1 && isAss && !streaming && (
                        <button type="button" className="icon-btn" title="Tạo lại" aria-label="Tạo lại" onClick={regenLast}>
                          <IconRegen size={14} />
                        </button>
                      )}
                      <button type="button" className="icon-btn danger" title="Xóa từ đây" aria-label="Xóa từ đây" onClick={() => {
                        updateChat(c => ({ ...c, messages: c.messages.slice(0, idx) }));
                      }}>
                        <IconTrash size={14} />
                      </button>
                    </div>
                  </div>

                  {m.reasoning && (
                    <details className="ed-more">
                      <summary>Suy nghĩ ({m.reasoning.length} ký tự)</summary>
                      <pre className="st-zone-pre">{m.reasoning}</pre>
                    </details>
                  )}

                  {editingMsgId === m.id ? (
                    <div className="pg-edit-box">
                      <textarea rows={4} value={editingText} onChange={e => setEditingText(e.target.value)} />
                      <div className="row-actions">
                        <button type="button" className="primary" onClick={() => {
                          updateChat(c => ({ ...c, messages: c.messages.map(x => (x.id === m.id ? { ...x, content: editingText } : x)) }));
                          setEditingMsgId(null);
                        }}>Lưu</button>
                        <button type="button" onClick={() => setEditingMsgId(null)}>Thôi</button>
                      </div>
                    </div>
                  ) : (
                    <div className="pg-msg-body">{m.content}</div>
                  )}

                  {(tel || m.request) && (
                    <div className="pg-tel">
                      {tel && (
                        <>
                          <span className="pg-metric">{tel.provider || cfg.provider}</span>
                          {tel.ttft_ms != null && <span className="pg-metric">TTFT {(tel.ttft_ms / 1000).toFixed(2)}s</span>}
                          {tel.total_ms != null && <span className="pg-metric">Tổng {(tel.total_ms / 1000).toFixed(2)}s</span>}
                          {tel.tok_per_s != null && <span className="pg-metric">{tel.tok_per_s} tok/s</span>}
                          {pt > 0 && (
                            <span className={`pg-metric ${cachePct && cachePct > 0 ? 'st-tag ok' : ''}`}>
                              In {pt}{cachePct !== null ? ` · cache ${cachePct}%` : ''}
                            </span>
                          )}
                          {!!tel.reasoning_tokens && <span className="pg-metric">Think {tel.reasoning_tokens}</span>}
                          {!!tel.completion_tokens && <span className="pg-metric">Out {tel.completion_tokens}</span>}
                          {tel.cost != null && <span className="pg-metric">${Number(tel.cost).toFixed(5)}</span>}
                          {tel.finish_reason && tel.finish_reason !== 'stop' && <span className="st-tag warn">{tel.finish_reason}</span>}
                        </>
                      )}
                      {cacheZeroWarn && (
                        <span className="st-tag warn" title="Lượt >= 2 nhưng cached_tokens = 0">
                          <IconAlert size={12} /> Không trúng cache
                        </span>
                      )}
                      {m.request && (
                        <button type="button" className="ed-link" style={{ marginLeft: 'auto' }} onClick={() => setRawModal({ request: m.request, telemetry: tel })}>
                          <IconCode size={13} /> Raw JSON
                        </button>
                      )}
                    </div>
                  )}
                </motion.div>
              );
            })}

            {liveMsg && (
              <motion.div
                className="pg-msg assistant streaming"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={reduce ? { duration: 0.1 } : BUBBLE_SPRING}
              >
                <div className="pg-msg-head"><strong>Assistant (đang stream…)</strong></div>
                {liveMsg.reasoning && <pre className="st-zone-pre">{liveMsg.reasoning}</pre>}
                {liveMsg.content ? (
                  <div className="pg-msg-body">{liveMsg.content}</div>
                ) : !liveMsg.reasoning ? (
                  <div className="dots" style={{ padding: '4px 0' }} aria-label="đang chờ token"><span /><span /><span /></div>
                ) : null}
              </motion.div>
            )}
            {err && <p className="error-text" role="alert">{err}</p>}
          </div>
        </div>

        <div className="pg-composer">
          <div className="pg-comp-tools">
            <button type="button" className="ed-link" disabled={streaming} onClick={insertPrefill}>
              <IconPlus size={14} /> Chèn tin assistant mẫu (Prefill)
            </button>
            <button type="button" className="ed-link" disabled={streaming || !activeChat.messages.length} onClick={regenLast}>
              <IconRegen size={14} /> Tạo lại lượt cuối
            </button>
            <button type="button" className="ed-link" disabled={streaming || !activeChat.messages.length} onClick={() => updateChat(c => ({ ...c, messages: [] }))}>
              Xóa hội thoại
            </button>
          </div>
          <div className="composer">
            <textarea
              rows={2}
              value={input}
              placeholder="Nhập tin nhắn test…"
              onChange={e => setInput(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  sendUser();
                }
              }}
            />
            {streaming ? (
              <button type="button" className="send stop" onClick={() => abortRef.current?.abort()} aria-label="Dừng"><IconStop /></button>
            ) : (
              <button type="button" className="send" disabled={!input.trim()} onClick={sendUser} aria-label="Gửi"><IconSend /></button>
            )}
          </div>
        </div>
      </div>

      {widePg && (
        <div className="pg-side">
          {configPanel}
        </div>
      )}

      <SideDrawer side="right" open={cfgOpen && !widePg} onClose={() => setCfgOpen(false)} label="Cấu hình Model Test">
        {configPanel}
      </SideDrawer>

      <AnimatePresence>
        {rawModal && (
          <motion.div
            className="sheet-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => setRawModal(null)}
          >
            <motion.div
              className="sheet pg-raw-modal"
              role="dialog"
              aria-label="Raw Request & Telemetry"
              onClick={e => e.stopPropagation()}
              initial={reduce ? { opacity: 0 } : { y: 40, opacity: 0 }}
              animate={{ y: 0, opacity: 1 }}
              exit={reduce ? { opacity: 0 } : { y: 40, opacity: 0 }}
              transition={{ type: 'spring', stiffness: 420, damping: 36 }}
            >
              <div className="sheet-head">
                <strong>Raw Request & Telemetry</strong>
                <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  <button
                    type="button"
                    className="icon-btn"
                    title="Sao chép JSON"
                    aria-label="Sao chép JSON"
                    onClick={() => navigator.clipboard?.writeText(JSON.stringify(rawModal, null, 2))}
                  >
                    <IconCopy size={16} />
                  </button>
                  <button type="button" className="icon-btn" onClick={() => setRawModal(null)} aria-label="Đóng"><IconClose size={18} /></button>
                </div>
              </div>
              <pre className="st-zone-pre">{JSON.stringify(rawModal, null, 2)}</pre>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
