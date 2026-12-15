import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useState } from 'react';
import type { Pack } from '../types';
import { nameOf } from '../world';
import { cacheLine, DirectionView, PREFIX_LABEL } from './Debug';
import { IconClose } from './Icons';

type Trace = Record<string, any>;

function pick(trace: Trace, key: string): any {
  return trace?.v3_meta?.[key] ?? trace?.[key];
}

const usd = (v: number) => '$' + v.toFixed(5);

function costLine(costs: Record<string, number>, total: number): string {
  const parts = Object.entries(costs).filter(([, v]) => Number(v) > 0).map(([k, v]) => k + ' ' + usd(Number(v)));
  return [usd(total), ...parts].join(' · ');
}

function answerText(a: any): string {
  if (!a) return 'chưa trả lời';
  if (a.option) return '→ ' + a.option + ' (tin ' + Math.round((a.confidence || 0) * 100) + '%)';
  if (a.probability != null) return '→ khả năng ' + Math.round(a.probability * 100) + '%';
  return JSON.stringify(a);
}

/** Side drawer: why this NPC spoke, inner state, rounds, cost. */
export function XrayDrawer({ sessionId, turnId, pack, onClose }: { sessionId: string | null; turnId: number | null; pack: Pack | null; onClose: () => void }) {
  const reduce = useReducedMotion();
  const [trace, setTrace] = useState<Trace | null>(null);
  const [err, setErr] = useState('');

  useEffect(() => {
    if (!sessionId || turnId == null) return;
    setTrace(null);
    setErr('');
    fetch(`/api/group/trace?session=${encodeURIComponent(sessionId)}&turn=${turnId}`)
      .then(r => r.json().then(b => (r.ok ? setTrace(b) : setErr(b.error || `HTTP ${r.status}`))))
      .catch(e => setErr(String(e)));
  }, [sessionId, turnId]);

  useEffect(() => {
    if (turnId == null) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [turnId, onClose]);

  const rawAppr = pick(trace || {}, 'appraisals') || [];
  const appraisals: any[] = Array.isArray(rawAppr) ? rawAppr : Object.values(rawAppr);
  const questions: any[] = pick(trace || {}, 'next_questions') || [];
  const rounds: any[] = pick(trace || {}, 'decision_rounds') || [];
  const costs: Record<string, number> = pick(trace || {}, 'costs') || {};
  const total = Object.values(costs).reduce((a, b) => a + (Number(b) || 0), 0);
  const responder = pick(trace || {}, 'responder');
  const source = pick(trace || {}, 'stage1_source');
  const direction = pick(trace || {}, 'direction');

  return (
    <AnimatePresence>
      {turnId != null && (
        <motion.div className="sheet-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
          <motion.aside className="drawer" role="dialog" aria-label="X-Ray" onClick={e => e.stopPropagation()}
            initial={{ x: reduce ? 0 : 40, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: reduce ? 0 : 40, opacity: 0 }}
            transition={{ type: 'spring', stiffness: 420, damping: 38 }}>
            <div className="sheet-head">
              <strong>X-Ray lượt #{turnId}</strong>
              <button type="button" className="icon-btn" onClick={onClose} aria-label="Đóng"><IconClose /></button>
            </div>
            {err && <p className="error-text">{err}</p>}
            {!trace && !err && <p className="muted">Đang tải…</p>}
            {trace && (
              <>
                {responder && (
                  <section>
                    <h4>Vì sao người này nói</h4>
                    <p>{nameOf(pack, responder.speaker || '')} · {responder.reason}{responder.collective_all ? ' · gọi cả nhóm' : ''}</p>
                    {source && <p className="muted">Phân tích lượt: {source === 'logic_llm' ? 'Logic LLM' : source}</p>}
                  </section>
                )}
                {direction && (
                  <section>
                    <h4>Đạo diễn</h4>
                    <DirectionView pack={pack} direction={direction} />
                  </section>
                )}
                {appraisals.length > 0 && (
                  <section>
                    <h4>Nội tâm từng NPC</h4>
                    <ul className="xr-list">
                      {appraisals.map((a, i) => (
                        <li key={i}>
                          <strong>{nameOf(pack, a.id || a.char_id || '')}</strong>
                          {a.stance_label && <span className="tag">{a.stance_label}</span>}
                          {a.intensity != null && <span className="tag">mức {a.intensity}/3</span>}
                          {a.toward && <div className="muted">hướng về {nameOf(pack, a.toward)}</div>}
                          {a.drive_text && <div className="muted">{String(a.drive_text).slice(0, 180)}</div>}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
                {questions.length > 0 && (
                  <section>
                    <h4>Câu hỏi tình huống tiếp theo</h4>
                    <ul className="xr-list">
                      {questions.map((q, i) => (
                        <li key={i}>
                          <div>{q.question || q.text || q.kind}</div>
                          <div className="muted">{answerText(q.answer)}</div>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
                {rounds.length > 0 && (
                  <section>
                    <h4>Vòng decision</h4>
                    <ul className="xr-list">
                      {rounds.map((r, i) => <li key={i}>{r.round} · {r.status}{r.ms != null ? ` · ${r.ms} ms` : ''}</li>)}
                    </ul>
                  </section>
                )}
                {total > 0 && (
                  <section>
                    <h4>Chi phí lượt</h4>
                    <p className="muted">{costLine(costs, total)}</p>
                  </section>
                )}
                {trace.zones_info && (
                  <section>
                    <h4>Prompt Writer theo 4 Zone</h4>
                    <p className="muted">
                      {cacheLine(trace.output?.usage)}Prefix so với lượt trước: {PREFIX_LABEL[trace.zones_info.cache_status] || '—'} · Zone 1–2: {trace.zones_info.prefix_tokens ?? 0} tok · Tổng: {trace.zones_info.total_tokens ?? 0} tok
                    </p>
                    {(['z1', 'z2', 'z3', 'z4'] as const).map(z => trace.zones_info[z] && (
                      <details key={z} className="xr-zone">
                        <summary>{trace.zones_info[z].label || z} <span className="muted">~{trace.zones_info[z].tokens ?? 0} tok</span></summary>
                        <pre>{trace.zones_info[z].text || '(trống)'}</pre>
                      </details>
                    ))}
                  </section>
                )}
                {Array.isArray(trace.state_diff) && trace.state_diff.length > 0 && (
                  <section>
                    <h4>Trạng thái thay đổi</h4>
                    <ul className="xr-list">
                      {trace.state_diff.map((d: any, i: number) => (
                        <li key={i}>
                          <strong>{d.label || d.key}</strong>
                          <div className="muted">{JSON.stringify(d.before)} → {JSON.stringify(d.after)}</div>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
                {trace.requests && (
                  <details>
                    <summary>Request gửi model (JSON thô)</summary>
                    {Object.entries(trace.requests).filter(([, v]) => v).map(([k, v]) => (
                      <div key={k}>
                        <h4>{k === 'pass1' ? 'Pass 1 (Writer)' : k === 'pass2' ? 'Pass 2 (sửa sau Gate)' : k}</h4>
                        <pre>{JSON.stringify(v, null, 2).slice(0, 60000)}</pre>
                      </div>
                    ))}
                  </details>
                )}
                <details>
                  <summary>Dữ liệu đầy đủ</summary>
                  <pre>{JSON.stringify(trace, null, 2).slice(0, 40000)}</pre>
                </details>
              </>
            )}
          </motion.aside>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
