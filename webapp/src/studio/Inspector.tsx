/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { api, streamSse, type LibraryItemMeta, type VerifyIssue, type VerifyReport } from '../api';
import { IconAlert, IconCheck, IconFlask, IconPlay, IconRegen, IconSliders, IconStop, IconWand } from '../components/Icons';
import { formatRp } from '../world';

export type InspectorTab = 'verify' | 'preview' | 'ai' | 'sandbox';
type DryMode = 'pronouns' | 'triggers' | 'zones' | 'schedule';

const VIBES = ['relaxed', 'lively', 'awkward', 'sensual', 'dramatic', 'conflict', 'intimate'];
const CHANNELS: [string, string][] = [['in_person', 'Gặp trực tiếp'], ['dm_text', 'Nhắn riêng']];
const SITUATIONS: [string, string][] = [
  ['normal', 'Bình thường'],
  ['private', 'Riêng tư 1-1'],
  ['public_formal', 'Nơi đông người'],
  ['tense', 'Căng thẳng / giận'],
];

const SANDBOX_PRESETS: { label: string; channel: string; vibe: string; text: string }[] = [
  { label: 'Chào thường ngày', channel: 'in_person', vibe: 'lively', text: 'Chào, nãy giờ làm gì đấy?' },
  { label: 'Nhờ một việc', channel: 'in_person', vibe: 'lively', text: 'Lát nữa giúp mình kiểm tra lại danh sách với nhé, xong báo mình liền.' },
  { label: 'Riêng tư / Căng thẳng', channel: 'in_person', vibe: 'dramatic', text: 'Ra góc riêng nói chuyện chút đi, chuyện hôm qua tính sao đây?' },
];

export function Inspector({
  kind,
  data,
  report,
  libraryChars,
  onReplaceData,
  onJump,
  activeTab,
  onTab,
}: {
  kind: 'char' | 'world';
  data: Record<string, any>;
  report: VerifyReport | null;
  libraryChars: LibraryItemMeta[];
  onReplaceData: (next: Record<string, any>, label?: string) => void;
  onJump: (at: string) => void;
  activeTab: InspectorTab;
  onTab: (t: InspectorTab) => void;
}) {
  // ---- Verify state ----
  const [filter, setFilter] = useState<'all' | 'err' | 'warn'>('all');
  const [fixBusy, setFixBusy] = useState('');
  const [fixPhase, setFixPhase] = useState('');
  const [verifyErr, setVerifyErr] = useState('');
  const [aiPatch, setAiPatch] = useState<{ summary: string; data: Record<string, any>; report: VerifyReport; cost?: number } | null>(null);

  // ---- Dry-run state ----
  const [dryMode, setDryMode] = useState<DryMode>('pronouns');
  const [situation, setSituation] = useState('normal');
  const [channel, setChannel] = useState('in_person');
  const [vibe, setVibe] = useState('lively');
  const [speakerId, setSpeakerId] = useState('');
  const [locationId, setLocationId] = useState('');
  const [sampleText, setSampleText] = useState('Chuyện lúc nãy ổn chưa?');
  const [dryBusy, setDryBusy] = useState(false);
  const [dryResult, setDryResult] = useState<Record<string, any> | null>(null);
  const [dryErr, setDryErr] = useState('');
  const [schedSlotIdx, setSchedSlotIdx] = useState(0);

  // ---- AI Co-Pilot state ----
  const [brief, setBrief] = useState('');
  const [dialect, setDialect] = useState('');
  const [charCount, setCharCount] = useState(3);
  const [selectedChars, setSelectedChars] = useState<string[]>([]);
  const [nsfw, setNsfw] = useState(false);
  const [preferModel, setPreferModel] = useState<'logic' | 'writer'>('logic');
  const [aiBusy, setAiBusy] = useState(false);
  const [aiPhase, setAiPhase] = useState('');
  const [aiDraft, setAiDraft] = useState<{ data: Record<string, any>; report: VerifyReport; repaired?: boolean; cost?: number } | null>(null);
  const [aiErr, setAiErr] = useState('');

  // ---- Sandbox state ----
  type SbTurn = {
    user: string;
    speakerName: string;
    content: string;
    reasoning?: string;
    pronounCheck?: { ok: boolean; slip?: any };
    loreEntries?: { entry: string; status: string }[];
    cost?: number;
  };
  const [sbTurns, setSbTurns] = useState<SbTurn[]>([]);
  const [sbInput, setSbInput] = useState('');
  const [sbLogic, setSbLogic] = useState(false);
  const [sbStreaming, setSbStreaming] = useState(false);
  const [sbLive, setSbLive] = useState<{ content: string; reasoning: string; phase: string } | null>(null);
  const [sbErr, setSbErr] = useState('');
  const sbAbort = useRef<AbortController | null>(null);
  const reduce = useReducedMotion();

  const castList: { id: string; name: string }[] = kind === 'char'
    ? [{ id: data.id || 'nv', name: data.meta?.name || 'Nhân vật' }]
    : (data.cast || []).map((c: any) => ({
        id: c.char_id,
        name: data.characters?.[c.char_id]?.meta?.name || c.char_id,
      }));
  const locList: { id: string; name: string }[] = kind === 'char'
    ? []
    : Object.entries(data.locations || {}).map(([id, n]: [string, any]) => ({ id, name: n?.name || id }));

  const effSpeaker = castList.some(c => c.id === speakerId) ? speakerId : (castList[0]?.id || '');
  const effLoc = locList.some(l => l.id === locationId) ? locationId : (data.opening?.user_start_location || locList[0]?.id || '');

  useEffect(() => {
    setDryResult(null);
    setAiPatch(null);
  }, [kind, dryMode]);

  // ---- Verify actions ----
  const issues = (report?.issues || []).filter(it => filter === 'all' || it.level === filter);
  const errCount = (report?.issues || []).filter(it => it.level === 'err').length;
  const warnCount = (report?.issues || []).filter(it => it.level === 'warn').length;

  const runQuickFix = async (issue: VerifyIssue) => {
    if (!issue.fix) return;
    setFixBusy(issue.code);
    setVerifyErr('');
    try {
      const r = await api.creatorQuickFix(kind, data, issue.fix);
      onReplaceData(r.data, `Đã áp dụng: ${issue.fix.label}`);
    } catch (e) {
      setVerifyErr((e as Error).message);
    } finally {
      setFixBusy('');
    }
  };

  const runAiFix = async () => {
    if (!report?.issues?.length) return;
    setFixBusy('ai_fix');
    setFixPhase('AI đang sửa…');
    setVerifyErr('');
    setAiPatch(null);
    try {
      const r = await api.creatorAssistStream(
        {
          action: 'fix_issues',
          kind,
          data,
          payload: { issues: report.issues.slice(0, 10) },
        },
        setFixPhase,
      );
      setAiPatch({
        summary: String(r.summary || 'Đã tạo bản sửa'),
        data: r.data as Record<string, any>,
        report: r.report as VerifyReport,
        cost: Number(r.cost || 0),
      });
    } catch (e) {
      setVerifyErr((e as Error).message);
    } finally {
      setFixBusy('');
      setFixPhase('');
    }
  };

  // ---- Dry-run ----
  const runPreview = async () => {
    setDryBusy(true);
    setDryErr('');
    try {
      const res = await api.creatorPreview({
        mode: dryMode,
        kind,
        data,
        situation,
        channel,
        vibe,
        speaker_id: effSpeaker,
        location_id: effLoc,
        sample_text: sampleText,
      });
      setDryResult(res);
    } catch (e) {
      setDryErr((e as Error).message);
    } finally {
      setDryBusy(false);
    }
  };

  // ---- AI Draft ----
  const runDraft = async () => {
    if (!brief.trim()) return;
    setAiBusy(true);
    setAiErr('');
    setAiPhase('Đang kết nối AI…');
    setAiDraft(null);
    try {
      if (kind === 'char') {
        const r = await api.creatorAssistStream(
          {
            action: 'draft_char',
            brief,
            dialect,
            nsfw,
            prefer_model: preferModel,
          },
          setAiPhase,
        );
        setAiDraft({ data: r.char as Record<string, any>, report: r.report as VerifyReport, repaired: !!r.repaired, cost: Number(r.cost || 0) });
      } else {
        const r = await api.creatorAssistStream(
          {
            action: 'draft_world',
            brief,
            char_ids: selectedChars,
            char_count: charCount,
            nsfw,
            prefer_model: preferModel,
          },
          setAiPhase,
        );
        setAiDraft({ data: r.world as Record<string, any>, report: r.report as VerifyReport, repaired: !!r.repaired, cost: Number(r.cost || 0) });
      }
    } catch (e) {
      setAiErr((e as Error).message);
    } finally {
      setAiBusy(false);
      setAiPhase('');
    }
  };

  // ---- Sandbox turn ----
  const sendSandbox = async (text: string, ch = channel, vb = vibe, baseTurns = sbTurns) => {
    const msg = text.trim();
    if (!msg || sbStreaming) return;
    setSbStreaming(true);
    setSbErr('');
    setSbLive({ content: '', reasoning: '', phase: 'Đang chuẩn bị…' });
    const ctrl = new AbortController();
    sbAbort.current = ctrl;
    const history: Record<string, unknown>[] = [];
    baseTurns.forEach((t, idx) => {
      history.push({ turn_id: idx * 2 + 1, speaker: 'user', content: t.user });
      history.push({ turn_id: idx * 2 + 2, speaker: effSpeaker, content: t.content });
    });

    let liveContent = '';
    let liveReason = '';
    let doneData: any = null;
    try {
      await streamSse(
        '/v4/creator/sandbox-turn',
        {
          kind,
          data,
          history,
          user_msg: msg,
          speaker_id: effSpeaker,
          location_id: effLoc,
          channel: ch,
          vibe: vb,
          run_logic: sbLogic,
        },
        ev => {
          if (ev.type === 'phase') setSbLive(cur => cur ? { ...cur, phase: ev.label || '' } : cur);
          else if (ev.type === 'reasoning') {
            liveReason += ev.text || '';
            setSbLive(cur => cur ? { ...cur, reasoning: liveReason } : cur);
          } else if (ev.type === 'content') {
            liveContent += ev.text || '';
            setSbLive(cur => cur ? { ...cur, content: liveContent } : cur);
          } else if (ev.type === 'reset_content') {
            liveContent = '';
            setSbLive(cur => cur ? { ...cur, content: '' } : cur);
          } else if (ev.type === 'done') {
            doneData = ev;
          } else if (ev.type === 'error') {
            setSbErr(ev.text || 'Lỗi thử thoại.');
          }
        },
        { signal: ctrl.signal },
      );
      if (doneData) {
        setSbTurns([...baseTurns, {
          user: msg,
          speakerName: doneData.speaker_name || effSpeaker,
          content: doneData.content || liveContent,
          reasoning: doneData.reasoning || liveReason,
          pronounCheck: doneData.pronoun_check,
          loreEntries: doneData.lore_entries,
          cost: doneData.usage?.cost,
        }]);
        setSbInput('');
      }
    } catch (e) {
      if ((e as Error).name !== 'AbortError') setSbErr((e as Error).message);
    } finally {
      setSbStreaming(false);
      setSbLive(null);
      sbAbort.current = null;
    }
  };

  return (
    <aside className="st-insp" aria-label="Kiểm tra và hỗ trợ từ Engine">
      <div className="seg st-insp-tabs" role="tablist" aria-label="Công cụ Engine">
        {([
          ['verify', 'Kiểm', <IconAlert size={14} />, errCount],
          ['preview', 'Mô phỏng', <IconSliders size={14} />, 0],
          ['ai', 'AI Soạn', <IconWand size={14} />, 0],
          ['sandbox', 'Thử thoại', <IconFlask size={14} />, 0],
        ] as const).map(([k, label, icon, badge]) => (
          <button
            key={k}
            type="button"
            role="tab"
            aria-selected={activeTab === k}
            className={`has-pill ${activeTab === k ? 'on' : ''}`}
            onClick={() => onTab(k)}
          >
            {icon} <span>{label}</span>
            {badge > 0 && <span className="ed-badge">{badge}</span>}
            {activeTab === k && <motion.span layoutId="st-insp-pill" className="seg-pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
          </button>
        ))}
      </div>

      <div className="st-insp-body">
        <AnimatePresence mode="wait" initial={false}>
        {activeTab === 'verify' && (
          <motion.div
            key="insp-verify"
            className="st-verify"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduce ? 0.1 : 0.15 }}
          >
            <div className="st-filter-row">
              <button type="button" className={filter === 'all' ? 'on' : ''} onClick={() => setFilter('all')}>Tất cả ({errCount + warnCount})</button>
              <button type="button" className={filter === 'err' ? 'on' : ''} onClick={() => setFilter('err')}>Lỗi ({errCount})</button>
              <button type="button" className={filter === 'warn' ? 'on' : ''} onClick={() => setFilter('warn')}>Cảnh báo ({warnCount})</button>
            </div>
            {report?.stats && (
              <p className="muted st-stats">
                {kind === 'char'
                  ? `Hồ sơ ~${report.stats.est_profile_tokens || 0} token · ${report.stats.modules || 0} module`
                  : `${report.stats.chars || 0} nhân vật · ${report.stats.locations || 0} nơi · Lore cố định ~${report.stats.est_always_lore_tokens || 0} token`}
              </p>
            )}
            {!issues.length && (
              <p className="ed-issue ok"><IconCheck size={16} /> Không có vấn đề nào ở bộ lọc hiện tại.</p>
            )}
            {issues.map((it, i) => (
              <motion.div key={`${it.code}-${i}`} layout="position" className={`st-issue-card ${it.level}`}>
                <button type="button" className="st-issue-msg" onClick={() => onJump(it.at)}>
                  <IconAlert size={15} />
                  <span>{it.message}</span>
                </button>
                {it.suggestion && <small className="muted">{it.suggestion}</small>}
                {it.fix && (
                  <button
                    type="button"
                    className="st-mini-btn"
                    disabled={!!fixBusy}
                    onClick={() => runQuickFix(it)}
                  >
                    <IconCheck size={13} /> {fixBusy === it.code ? 'Đang sửa…' : it.fix.label}
                  </button>
                )}
              </motion.div>
            ))}
            {(errCount + warnCount > 0) && (
              <div className="row-actions">
                <button type="button" disabled={!!fixBusy} onClick={runAiFix}>
                  <IconWand size={15} /> {fixBusy === 'ai_fix' ? (fixPhase || 'AI đang sửa…') : 'AI đề xuất sửa hết'}
                </button>
              </div>
            )}
            {verifyErr && <p className="error-text" role="alert">{verifyErr}</p>}
            <AnimatePresence>
              {aiPatch && (
                <motion.div
                  className="ed-card st-diff"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0 }}
                  transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                >
                  <div className="ed-card-head">
                    <strong>Bản sửa đề xuất {aiPatch.cost ? `($${aiPatch.cost.toFixed(4)})` : ''}</strong>
                    <div className="row-actions">
                      <button type="button" className="primary" onClick={() => { onReplaceData(aiPatch.data, 'Đã áp dụng bản sửa AI.'); setAiPatch(null); }}>
                        Áp dụng
                      </button>
                      <button type="button" onClick={() => setAiPatch(null)}>Bỏ qua</button>
                    </div>
                  </div>
                  <p>{aiPatch.summary}</p>
                  <p className="muted">
                    Sau sửa: {aiPatch.report.errors.length} lỗi, {aiPatch.report.warnings.length} cảnh báo.
                  </p>
                </motion.div>
              )}
            </AnimatePresence>
          </motion.div>
        )}

        {activeTab === 'preview' && (
          <motion.div
            key="insp-preview"
            className="st-preview"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduce ? 0.1 : 0.15 }}
          >
            <div className="st-filter-row">
              <button type="button" className={dryMode === 'pronouns' ? 'on' : ''} onClick={() => setDryMode('pronouns')}>Xưng hô</button>
              <button type="button" className={dryMode === 'triggers' ? 'on' : ''} onClick={() => setDryMode('triggers')}>Lore & Module</button>
              <button type="button" className={dryMode === 'zones' ? 'on' : ''} onClick={() => setDryMode('zones')}>Prompt 4 Zone</button>
              {kind === 'world' && (
                <button type="button" className={dryMode === 'schedule' ? 'on' : ''} onClick={() => setDryMode('schedule')}>Lịch 4 buổi</button>
              )}
            </div>

            {dryMode !== 'schedule' && (
              <div className="st-dry-controls">
                {castList.length > 0 && dryMode !== 'pronouns' && (
                  <label className="ed-field">
                    <span>Người nói</span>
                    <select value={effSpeaker} onChange={e => setSpeakerId(e.target.value)}>
                      {castList.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  </label>
                )}
                {locList.length > 0 && (
                  <label className="ed-field">
                    <span>Địa điểm</span>
                    <select value={effLoc} onChange={e => setLocationId(e.target.value)}>
                      {locList.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
                    </select>
                  </label>
                )}
                <div className="ed-grid">
                  <label className="ed-field">
                    <span>Kênh</span>
                    <select value={channel} onChange={e => setChannel(e.target.value)}>
                      {CHANNELS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                    </select>
                  </label>
                  {dryMode === 'pronouns' ? (
                    <label className="ed-field">
                      <span>Hoàn cảnh</span>
                      <select value={situation} onChange={e => setSituation(e.target.value)}>
                        {SITUATIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                      </select>
                    </label>
                  ) : (
                    <label className="ed-field">
                      <span>Nhịp cảnh</span>
                      <select value={vibe} onChange={e => setVibe(e.target.value)}>
                        {VIBES.map(v => <option key={v} value={v}>{v}</option>)}
                      </select>
                    </label>
                  )}
                </div>
                {(dryMode === 'triggers' || dryMode === 'zones') && (
                  <label className="ed-field">
                    <span>Câu thoại thử từ người chơi</span>
                    <input value={sampleText} onChange={e => setSampleText(e.target.value)} />
                  </label>
                )}
              </div>
            )}

            <div className="row-actions">
              <button type="button" className="primary" disabled={dryBusy} onClick={runPreview}>
                <IconPlay size={14} /> {dryBusy ? 'Đang chạy engine…' : 'Chạy mô phỏng (0$)'}
              </button>
            </div>
            {dryErr && <p className="error-text" role="alert">{dryErr}</p>}

            {dryResult && dryMode === 'pronouns' && (
              <div className="st-dry-out">
                <table className="dbg-tbl st-pron-tbl">
                  <thead>
                    <tr><th>Từ → Tới</th><th>Xưng / Gọi</th><th>Chế độ</th></tr>
                  </thead>
                  <tbody>
                    {(dryResult.rows || []).map((r: any, i: number) => (
                      <tr key={i}>
                        <td><strong>{r.src_name}</strong> → {r.dst_name}</td>
                        <td>{r.self} / {r.call}</td>
                        <td>
                          <span className={`st-tag ${r.is_fallback ? 'warn' : 'ok'}`}>
                            {r.tier}{r.is_fallback ? ' (mềm)' : ''}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {dryResult && dryMode === 'triggers' && (
              <div className="st-dry-out">
                <p className="muted">Đã bật ({(dryResult.active || []).length}) · Lorebook {dryResult.total_tokens || 0}/{dryResult.budget || 1500} token</p>
                {(dryResult.active || []).map((a: any, i: number) => (
                  <div key={i} className="ed-issue ok">
                    <span><strong>{a.title}</strong> ({a.tokens} tok) — {a.reason}</span>
                  </div>
                ))}
                {(dryResult.skipped || []).length > 0 && (
                  <details className="ed-more" open>
                    <summary>Không bật ({dryResult.skipped.length})</summary>
                    {dryResult.skipped.map((s: any, i: number) => (
                      <div key={i} className="st-skip-row">
                        <strong>{s.title}</strong> <span className="muted">({s.source})</span>
                        <div className="muted">{s.reason}</div>
                      </div>
                    ))}
                  </details>
                )}
              </div>
            )}

            {dryResult && dryMode === 'zones' && (
              <div className="st-dry-out">
                <p className="muted">Tổng prompt Writer: ~{dryResult.total_tokens || 0} token · Người nói: {dryResult.speaker_name}</p>
                {(dryResult.zones || []).map((z: any) => (
                  <details key={z.key} className="st-zone-box" open={z.key === 'zone4'}>
                    <summary>
                      <strong>{z.label}</strong>
                      <span className="muted">~{z.est_tokens} tok</span>
                    </summary>
                    <pre className="st-zone-pre">{z.text || '(trống)'}</pre>
                  </details>
                ))}
              </div>
            )}

            {dryResult && dryMode === 'schedule' && dryResult.timeline && (
              <div className="st-dry-out">
                <div className="st-filter-row">
                  {(dryResult.timeline as any[]).map((sl, idx) => (
                    <button key={sl.slot} type="button" className={schedSlotIdx === idx ? 'on' : ''} onClick={() => setSchedSlotIdx(idx)}>
                      {sl.label}
                    </button>
                  ))}
                </div>
                {(dryResult.timeline[schedSlotIdx]?.places || []).map((pl: any) => (
                  <div key={pl.id} className="st-sched-place">
                    <strong>{pl.name}</strong>
                    <div className="st-sched-ppl">
                      {pl.people?.length
                        ? pl.people.map((p: any) => (
                            <span key={p.id} className={`st-chip-btn ${p.moved ? 'on' : ''}`}>{p.name}</span>
                          ))
                        : <span className="muted">trống</span>}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </motion.div>
        )}

        {activeTab === 'ai' && (
          <motion.div
            key="insp-ai"
            className="st-ai-pane"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduce ? 0.1 : 0.15 }}
          >
            <p className="muted">
              Mô tả ý tưởng {kind === 'char' ? 'nhân vật' : 'thế giới'} để AI sinh JSON chuẩn RP Lab, tự chạy qua Verify và sửa lỗi giọng nói nếu cần.
            </p>
            <label className="ed-field">
              <span>Ý tưởng (brief)</span>
              <textarea
                rows={4}
                value={brief}
                onChange={e => setBrief(e.target.value)}
                placeholder={kind === 'char'
                  ? 'Ví dụ: Nữ sinh viên kiến trúc 22 tuổi quê Cần Thơ, ngoài lạnh trong ấm, hay thức khuya làm đồ án...'
                  : 'Ví dụ: Khu trọ sinh viên 4 người ở Sài Gòn mùa mưa, có sân thượng, quán trà đá đầu hẻm...'}
              />
            </label>
            <div className="ed-grid">
              {kind === 'char' ? (
                <label className="ed-field">
                  <span>Phương ngữ</span>
                  <select value={dialect} onChange={e => setDialect(e.target.value)}>
                    <option value="">Tự chọn theo ý tưởng</option>
                    <option value="Nam Bộ">Nam Bộ</option>
                    <option value="Bắc Bộ">Bắc Bộ</option>
                    <option value="Trung Bộ">Trung Bộ</option>
                    <option value="Trung tính">Trung tính</option>
                  </select>
                </label>
              ) : (
                <label className="ed-field">
                  <span>Số nhân vật</span>
                  <input type="number" min={1} max={10} value={charCount} onChange={e => setCharCount(Math.max(1, Math.min(10, +e.target.value || 3)))} />
                </label>
              )}
              <label className="ed-field">
                <span>Model thực hiện</span>
                <select value={preferModel} onChange={e => setPreferModel(e.target.value as 'logic' | 'writer')}>
                  <option value="logic">Logic model (nhanh, chuẩn JSON)</option>
                  <option value="writer">Writer model (văn Việt tự nhiên)</option>
                </select>
              </label>
            </div>
            {kind === 'world' && libraryChars.length > 0 && (
              <details className="ed-more">
                <summary>Kéo sẵn nhân vật từ Thư viện ({selectedChars.length} đã chọn)</summary>
                <div className="st-pick-checks">
                  {libraryChars.map(c => {
                    const checked = selectedChars.includes(c.id);
                    return (
                      <label key={c.id} className="ed-check">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={e => setSelectedChars(list => e.target.checked ? [...list, c.id] : list.filter(x => x !== c.id))}
                        />
                        <span>{c.name} <small className="muted">({c.dialect || c.slug})</small></span>
                      </label>
                    );
                  })}
                </div>
              </details>
            )}
            <label className="ed-check">
              <input type="checkbox" checked={nsfw} onChange={e => setNsfw(e.target.checked)} />
              <span>Cho phép bối cảnh lãng mạn / 18+ (nhân vật ≥ 20 tuổi)</span>
            </label>
            <div className="row-actions">
              <button type="button" className="primary" disabled={aiBusy || !brief.trim()} onClick={runDraft}>
                <IconWand size={15} /> {aiBusy ? (aiPhase || 'Đang tạo & kiểm tra…') : 'Sinh nháp qua Verify'}
              </button>
            </div>
            {aiErr && <p className="error-text" role="alert">{aiErr}</p>}
            {aiDraft && (
              <div className="ed-card st-diff">
                <div className="ed-card-head">
                  <strong>Bản nháp sẵn sàng {aiDraft.cost ? `($${aiDraft.cost.toFixed(4)})` : ''}</strong>
                  <button
                    type="button"
                    className="primary"
                    onClick={() => {
                      onReplaceData(aiDraft.data, 'Đã nạp bản nháp AI vào trình soạn.');
                      setAiDraft(null);
                      onTab('verify');
                    }}
                  >
                    Nạp vào trình soạn
                  </button>
                </div>
                <p><strong>{aiDraft.data.meta?.name || 'Bản nháp'}</strong></p>
                <p className="muted">
                  Verify: {aiDraft.report.errors.length} lỗi, {aiDraft.report.warnings.length} cảnh báo
                  {aiDraft.repaired ? ' · đã tự sửa 1 lượt' : ''}.
                </p>
              </div>
            )}
          </motion.div>
        )}

        {activeTab === 'sandbox' && (
          <motion.div
            key="insp-sandbox"
            className="st-sandbox"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduce ? 0.1 : 0.15 }}
          >
            <div className="st-dry-controls">
              <div className="ed-grid">
                {castList.length > 0 && (
                  <label className="ed-field">
                    <span>Nhân vật đáp</span>
                    <select value={effSpeaker} onChange={e => setSpeakerId(e.target.value)}>
                      {castList.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  </label>
                )}
                <label className="ed-field">
                  <span>Kênh</span>
                  <select value={channel} onChange={e => setChannel(e.target.value)}>
                    {CHANNELS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                  </select>
                </label>
              </div>
              <div className="ed-grid">
                <label className="ed-field">
                  <span>Nhịp cảnh</span>
                  <select value={vibe} onChange={e => setVibe(e.target.value)}>
                    {VIBES.map(v => <option key={v} value={v}>{v}</option>)}
                  </select>
                </label>
                {kind === 'world' && (
                  <label className="ed-check" style={{ alignSelf: 'end' }}>
                    <input type="checkbox" checked={sbLogic} onChange={e => setSbLogic(e.target.checked)} />
                    <span>Chạy kèm Logic</span>
                  </label>
                )}
              </div>
            </div>

            <div className="st-quick-refs">
              {SANDBOX_PRESETS.map(pr => (
                <button
                  key={pr.label}
                  type="button"
                  className="st-chip-btn"
                  disabled={sbStreaming}
                  onClick={() => sendSandbox(pr.text, pr.channel, pr.vibe)}
                >
                  {pr.label}
                </button>
              ))}
              {sbTurns.length > 0 && !sbStreaming && (
                <button
                  type="button"
                  className="st-chip-btn"
                  onClick={() => {
                    const last = sbTurns[sbTurns.length - 1];
                    sendSandbox(last.user, channel, vibe, sbTurns.slice(0, -1));
                  }}
                >
                  <IconRegen size={12} /> Thử lại câu cuối
                </button>
              )}
              {sbTurns.length > 0 && !sbStreaming && (
                <button type="button" className="st-chip-btn" onClick={() => setSbTurns([])}>Xóa nháp</button>
              )}
            </div>

            <div className="st-sb-msgs">
              {!sbTurns.length && !sbLive && (
                <div className="empty-state" style={{ padding: '18px 12px', margin: '6px 0' }}>
                  <div className="empty-state-icon"><IconFlask size={20} /></div>
                  <strong>Thử thoại trực tiếp</strong>
                  <p>Chạy thử 1–3 lượt ngay trên card đang soạn để kiểm tra giọng nói và xưng hô (không lưu vào phiên chơi).</p>
                </div>
              )}
              {sbTurns.map((t, idx) => (
                <motion.div
                  key={idx}
                  className="msg-block"
                  initial={reduce ? { opacity: 0 } : { opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ type: 'spring', stiffness: 460, damping: 36 }}
                >
                  <div className="row mine">
                    <div className="bubble-wrap"><div className="bubble">{t.user}</div></div>
                  </div>
                  <div className="row">
                    <div className="bubble-wrap" style={{ maxWidth: '94%' }}>
                      <div className="who">
                        {t.speakerName}
                        {t.pronounCheck && (
                          <span className={`st-tag ${t.pronounCheck.ok ? 'ok' : 'err'}`} style={{ marginLeft: 6 }}>
                            {t.pronounCheck.ok ? 'Xưng hô chuẩn' : `Trượt: ${t.pronounCheck.slip?.slipped}`}
                          </span>
                        )}
                        {t.cost != null && <span className="muted" style={{ marginLeft: 6 }}>${Number(t.cost).toFixed(4)}</span>}
                      </div>
                      {t.reasoning && (
                        <details className="ed-more">
                          <summary>Suy nghĩ</summary>
                          <pre className="st-zone-pre">{t.reasoning}</pre>
                        </details>
                      )}
                      <div className="bubble">
                        <div className="text" dangerouslySetInnerHTML={{ __html: formatRp(t.content) }} />
                        {!!t.loreEntries?.length && (
                          <div className="st-sb-lore">
                            {t.loreEntries.map((le, j) => <span key={j} className="st-chip-btn">{le.entry}</span>)}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                </motion.div>
              ))}
              {sbLive && (
                <div className="row">
                  <div className="bubble-wrap" style={{ maxWidth: '94%' }}>
                    <div className="who">{sbLive.phase || 'Đang viết…'}</div>
                    {sbLive.content ? (
                      <div className="bubble streaming">
                        <div className="text" dangerouslySetInnerHTML={{ __html: formatRp(sbLive.content) }} />
                      </div>
                    ) : (
                      <div className="bubble dots" aria-label="đang viết"><span /><span /><span /></div>
                    )}
                  </div>
                </div>
              )}
              {sbErr && <p className="error-text" role="alert">{sbErr}</p>}
            </div>

            <form
              className="ed-inline"
              onSubmit={e => { e.preventDefault(); sendSandbox(sbInput); }}
            >
              <input
                value={sbInput}
                onChange={e => setSbInput(e.target.value)}
                placeholder="Nhập câu thử thoại…"
                aria-label="Câu thử thoại"
                disabled={sbStreaming}
              />
              {sbStreaming ? (
                <button type="button" className="danger" onClick={() => sbAbort.current?.abort()} aria-label="Dừng">
                  <IconStop size={15} />
                </button>
              ) : (
                <button type="submit" className="primary" disabled={!sbInput.trim()}>Gửi</button>
              )}
            </form>
          </motion.div>
        )}
        </AnimatePresence>
      </div>
    </aside>
  );
}
