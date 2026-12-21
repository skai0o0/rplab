import { useEffect, useState } from 'react';
import type { Message, Pack } from '../types';
import { nameOf } from '../world';

/** Debug mode, shared with the V3 page (same localStorage key). */
const KEY = 'rplab.debug';
export function useDebugMode(): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(() => { try { return JSON.parse(localStorage.getItem(KEY) || 'false') === true; } catch { return false; } });
  useEffect(() => {
    const sync = () => { try { setOn(JSON.parse(localStorage.getItem(KEY) || 'false') === true); } catch { /* ignore */ } };
    window.addEventListener('rplab-debug', sync);
    window.addEventListener('storage', sync);
    return () => { window.removeEventListener('rplab-debug', sync); window.removeEventListener('storage', sync); };
  }, []);
  const set = (v: boolean) => { localStorage.setItem(KEY, JSON.stringify(v)); window.dispatchEvent(new Event('rplab-debug')); };
  return [on, set];
}

export type PhaseStep = { label: string; at: number };

const usd = (v: unknown) => '$' + (Number(v) || 0).toFixed(5);
const short = (m?: string) => String(m || '').split('/').pop() || '';
const sec = (ms: number) => (ms / 1000).toFixed(1) + 's';

/** Prompt tokens the writer's provider really served from cache (not our own prefix comparison). */
export function cacheLine(u: any): string {
  const p = Number(u?.prompt_tokens) || 0;
  if (!p || u?.cached_tokens == null) return '';
  const c = Number(u.cached_tokens) || 0;
  return `Cache nhà cung cấp: ${c}/${p} tok (${Math.round((c / p) * 100)}%) · `;
}
export const PREFIX_LABEL: Record<string, string> = { hit: 'giữ nguyên', miss: 'đã đổi', first: 'lượt đầu' };

/** Total cost of one turn: the writer's bill plus Logic, Decision and embedding. */
export function turnCost(m: Message): number | null {
  const u = m.usage as any;
  if (!u) return null;
  if (u.cost != null) return Number(u.cost) || 0;
  return u.extra_cost ? Number(u.extra_cost) : null;
}

export function sessionCost(history: Message[]): number {
  return history.reduce((a, m) => a + (turnCost(m) || 0), 0);
}

const STATUS: Record<string, string> = { selected: 'chọn', queued: 'xếp hàng', deferred_audience: 'chờ lộ công khai', blocked: 'chặn', skipped: 'bỏ qua' };
const ROUND: Record<string, string> = { ok: 'chạy', skipped: 'bỏ qua', error: 'lỗi', blocked: 'hết lượt' };
const WORLD_KIND: Record<string, string> = { arrive: 'tìm tới', leave: 'bỏ đi', move: 'chuyển chỗ', mood: 'tâm trạng', bond: 'quan hệ', happening: 'biến cố' };

function worldLine(pack: Pack | null, w: any): string {
  const who = w.actor ? nameOf(pack, w.actor) + ' ' : '';
  const tail = w.kind === 'mood' ? `→ ${w.mood}`
    : w.kind === 'bond' ? `${w.axis} ${w.dir === 'up' ? '↑' : '↓'} với ${nameOf(pack, w.toward)}${w.after != null ? ` (${w.before}→${w.after})` : ''}`
    : w.kind === 'arrive' ? (w.now === false ? `đang trên đường (${w.travel_min} phút)` : w.now ? 'tới ngay' : '')
    : w.kind === 'leave' || w.kind === 'move' ? `${w.to ? '→ ' + w.to : ''}${w.after_step ? ' sau bước của mình' : ''}`
    : w.text || '';
  return `${WORLD_KIND[w.kind] || w.kind}: ${who}${tail}${w.why ? ` · ${w.why}` : ''}`;
}

const VIA: Record<string, string> = { in_person: 'trực tiếp', aside: 'nói riêng', call: 'gọi điện', text: 'nhắn tin' };

/** The steps Logic planned as director, the world events applied, and what the engine dropped. */
export function DirectionView({ pack, direction, locs }: { pack: Pack | null; direction: any; locs?: Record<string, { name?: string }> }) {
  if (!direction) return null;
  const applied: any[] = direction.applied || [];
  const world: any[] = applied.length ? applied : direction.world || [];
  const place = (id: string) => locs?.[id]?.name || id;
  return (
    <ul className="dbg-list">
      {(direction.steps || []).map((b: any, i: number) => (
        <li key={'b' + i}>
          <strong>{i + 1}. {b.label || nameOf(pack, b.actor)}</strong> <span className="tag">{b.action_type}</span>
          {b.mode === 'act' && <span className="tag">hành động</span>}
          {b.engine && <span className="tag">engine thêm</span>}
          <span className="muted"> {VIA[b.via] || b.via} @ {place(b.location)}{(b.targets || []).length ? ` → ${(b.targets || []).map((t: string) => nameOf(pack, t)).join(', ')}` : ''}{b.then_go ? ` · rồi đi ${place(b.then_go)}${(b.with || []).length ? ' cùng ' + b.with.map((c: string) => nameOf(pack, c)).join(', ') : ''}` : ''}</span>
        </li>
      ))}
      {world.map((w, i) => <li key={'w' + i}><span className="muted">{worldLine(pack, w)}</span></li>)}
      {(direction.dropped || []).map((d: string, i: number) => <li key={'d' + i} className="err"><span className="muted">Engine bỏ: {d}</span></li>)}
    </ul>
  );
}

const OWED_STATUS: Record<string, string> = {
  open: 'chưa trả lời', accepted: 'đã nhận', done: 'xong', refused: 'từ chối', cancelled: 'rút lại', expired: 'hết hạn',
};
const OWED_BY: Record<string, string> = { logic: 'Logic', player: 'người chơi', director: 'đạo diễn', engine: 'engine', relay: 'chuyển lời' };

/** What characters owe (rplab/world/commitments.py): this turn's changes, what was dropped, what is still open. */
export function CommitmentsView({ pack, owed }: { pack: Pack | null; owed: any }) {
  if (!owed) return null;
  return (
    <ul className="dbg-list">
      {(owed.changes || []).map((c: any, i: number) => (
        <li key={'c' + i} className="on">
          <strong>{c.id}</strong> <span className="tag">{OWED_STATUS[c.status] || c.status}</span>
          <span className="muted"> {c.task ? `${nameOf(pack, c.owner)}: ${c.task}` : ''}{c.by ? ` · bởi ${OWED_BY[c.by] || c.by}` : ''}{c.told ? ` → ${nameOf(pack, c.told)} biết` : ''}</span>
        </li>
      ))}
      {(owed.open || []).map((c: any, i: number) => (
        <li key={'o' + i}>
          <strong>{c.id}</strong> <span className="tag">{OWED_STATUS[c.status] || c.status}</span>
          <span className="muted"> {nameOf(pack, c.owner)} → {nameOf(pack, c.requester)}: {c.task}</span>
        </li>
      ))}
      {(owed.dropped || []).map((d: string, i: number) => <li key={'d' + i} className="err"><span className="muted">Engine bỏ: {d}</span></li>)}
    </ul>
  );
}

const PARTS: [string, string][] = [['logic', 'Logic'], ['decision', 'Decision'], ['embed', 'Embedding'], ['writer', 'Writer']];

/**
 * Everything the engine decided for one turn, read from the message itself (the same fields the
 * V3 page showed). Works on the live turn too: it fills in as the director, thinking and usage arrive.
 */
export function DebugPanel({ pack, msg, steps, live }: { pack: Pack | null; msg: Message; steps?: PhaseStep[]; live?: boolean }) {
  const m = msg as any;
  const d = m.director || {};
  const vm = m.v3_meta || d.v3_meta || {};
  const u = m.usage || {};
  const wr = m.writer_route || d.writer_route || {};
  const cb = u.cost_breakdown || {};
  const lore: { entry: string; book: string; status: string; tokens?: number; position?: string }[] = m.lore?.entries || [];
  const vcost = vm.costs || {};
  const models: Record<string, string> = {
    logic: vm.models?.logic || '',
    decision: vm.models?.decision || '',
    embed: vm.embedding?.model || u.embedding?.model || '',
    writer: wr.active_model ? `${wr.active_provider ? wr.active_provider + '/' : ''}${wr.active_model}` : '',
  };
  const partCost = (k: string) => cb[k] ?? vcost[k];
  const total = turnCost(m);
  const responder = vm.responder || {};
  const cands: any[] = vm.candidates_debug || [];
  const rounds: any[] = vm.decision_rounds || [];
  const apprRaw = vm.appraisals || {};
  const appraisals: any[] = Array.isArray(apprRaw) ? apprRaw : Object.values(apprRaw);
  const handoff = vm.handoff || m.stateInfo;
  const af = vm.active_frame || {};
  const clk = (c: any) => (c && c.hour != null ? `${String(c.hour).padStart(2, '0')}:${String(c.minute ?? 0).padStart(2, '0')}` : '');
  const moves: any[] = [...(vm.entity_moves || []), ...(m.post_reply_moves || [])];
  const speakerId = responder.speaker || d.speaker || m.speaker;
  const t0 = steps?.[0]?.at;

  const head = [
    models.writer && short(models.writer),
    u.secs != null && `${u.secs}s`,
    u.prompt_tokens != null && `vào ${u.prompt_tokens}`,
    u.completion_tokens != null && `ra ${u.completion_tokens}`,
    u.reasoning_tokens && `nghĩ ${u.reasoning_tokens}`,
    total != null && usd(total),
  ].filter(Boolean).join(' · ');

  return (
    <div className={`dbg ${live ? 'live' : ''}`}>
      {head && <div className="dbg-head">{head}</div>}

      {steps && steps.length > 0 && (
        <details className="dbg-sec" open={live}>
          <summary>Tiến trình{live ? ' (đang chạy)' : ''}</summary>
          <ol className="dbg-steps">
            {steps.map((s, i) => <li key={i}><span>{s.label}</span><em>{t0 != null ? sec(s.at - t0) : ''}</em></li>)}
          </ol>
        </details>
      )}

      {(speakerId || d.turn_type_label) && (
        <details className="dbg-sec" open={live}>
          <summary>Quyết định: {nameOf(pack, speakerId)}{responder.reason || d.speaker_why ? ` · ${responder.reason || d.speaker_why}` : ''}</summary>
          <dl className="dbg-kv">
            {d.turn_type_label && <><dt>Loại lượt</dt><dd>{d.turn_type_label}{d.scene_vibe ? ` · nhịp ${d.scene_vibe}` : ''}</dd></>}
            {(vm.stage1_source || vm.continuity_action) && <><dt>Phân tích</dt><dd>{[vm.stage1_source, vm.continuity_action, af.state_id || m.delivery_state].filter(Boolean).join(' · ')}</dd></>}
            {vm.responder_trigger && <><dt>Kích hoạt</dt><dd>{vm.responder_trigger}{responder.score != null ? ` · điểm ${responder.score}` : ''}</dd></>}
            {(d.reaction_action || m.reaction_action) && <><dt>Phản ứng</dt><dd>{d.reaction_action || m.reaction_action}{d.reaction_toward ? ` → ${nameOf(pack, d.reaction_toward)}` : ''}</dd></>}
            {vm.clock_before && <><dt>Thời gian</dt><dd>{clk(vm.clock_before)} → {clk(vm.clock_after)}{vm.duration_minutes ? ` (+${vm.duration_minutes} phút)` : ''}{vm.time_reason ? ` · ${vm.time_reason}` : ''}</dd></>}
            {moves.length > 0 && <><dt>Di chuyển</dt><dd>{moves.map(mv => `${mv.actor_name || nameOf(pack, mv.actor_id)}: ${mv.from_name || mv.from || '?'} → ${mv.to_name || mv.to}`).join(' · ')}</dd></>}
            {handoff && (handoff.next_speaker || handoff.stop_reason) && <><dt>Sau lượt</dt><dd>{handoff.next_speaker ? `gọi tiếp ${nameOf(pack, handoff.next_speaker)} (${handoff.next_why || ''})` : `dừng (${handoff.stop_reason})`}</dd></>}
          </dl>
          {vm.logic_error && <p className="dbg-warn">Logic LLM lỗi, đã dùng luật dự phòng: {String(vm.logic_error)}</p>}
          {cands.length > 0 && (
            <ul className="dbg-list">
              {cands.map((c, i) => (
                <li key={i} className={c.status === 'selected' ? 'on' : ''}>
                  <strong>{c.name || nameOf(pack, c.id)}</strong> <span className="tag">{STATUS[c.status] || c.status}</span>
                  <span className="muted"> {c.role} · {c.score}{c.reason ? ` · ${c.reason}` : ''}</span>
                </li>
              ))}
            </ul>
          )}
        </details>
      )}

      {vm.direction && (
        <details className="dbg-sec" open={live}>
          <summary>Đạo diễn · {(vm.direction.steps || []).length} bước{(vm.direction.world || []).length ? ` · ${(vm.direction.world || []).length} thay đổi` : ''}</summary>
          <DirectionView pack={pack} direction={vm.direction} />
        </details>
      )}
      {vm.commitments && (
        <details className="dbg-sec" open={live && (vm.commitments.changes || []).length > 0}>
          <summary>Việc đang nợ · {(vm.commitments.open || []).length} mở{(vm.commitments.changes || []).length ? ` · ${(vm.commitments.changes || []).length} thay đổi` : ''}</summary>
          <CommitmentsView pack={pack} owed={vm.commitments} />
        </details>
      )}
      {vm.director_beat && (
        <details className="dbg-sec">
          <summary>
            {typeof vm.director_beat.index === 'number'
              ? `Bước ${vm.director_beat.index + 1} của kịch bản`
              : vm.director_beat.engine === 'autonomous_hook'
                ? 'Mầm sự kiện tự vận hành'
                : vm.director_beat.engine === 'thread'
                  ? 'Nhịp nối mạch (Tiếp diễn)'
                  : 'Nhịp đạo diễn'}
          </summary>
          <p className="muted">
            {vm.director_beat.label || vm.director_beat.actor} · {vm.director_beat.action_type}
            {vm.director_beat.hook_fact ? ` — ${vm.director_beat.hook_fact}` : ''}
          </p>
        </details>
      )}

      {lore.length > 0 && (
        <details className="dbg-sec">
          <summary>Lorebook · {lore.filter(r => r.position).length}/{lore.length} mục · {m.lore?.tokens || 0} token</summary>
          <ul className="dbg-list">
            {lore.map((r, i) => (
              <li key={i} className={r.position ? 'on' : ''}>
                <strong>{r.entry}</strong> <span className="tag">{r.position === 'core' ? 'luôn bật' : r.position ? 'trong cảnh' : 'bỏ qua'}</span>
                <span className="muted"> {r.book} · {r.status}{r.tokens ? ` · ${r.tokens} token` : ''}</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {(rounds.length > 0 || appraisals.length > 0) && (
        <details className="dbg-sec">
          <summary>Decision{models.decision ? ` · ${short(models.decision)}` : ''}{rounds.length ? ` · ${rounds.length} vòng` : ''}</summary>
          {rounds.length > 0 && (
            <ul className="dbg-list">
              {rounds.map((r, i) => (
                <li key={i} className={r.status === 'error' ? 'err' : ''}>
                  <strong>{r.round}</strong> <span className="tag">{ROUND[r.status] || r.status}</span>
                  <span className="muted">{r.ms != null ? ` ${Math.round(r.ms)} ms` : ''}{r.questions ? ` · ${r.questions} câu` : ''}{r.cost ? ` · ${usd(r.cost)}` : ''}{r.reason ? ` · ${r.reason}` : ''}</span>
                  {r.error && <div className="dbg-warn">{r.error}</div>}
                </li>
              ))}
            </ul>
          )}
          {appraisals.length > 0 && (
            <ul className="dbg-list">
              {appraisals.map((a, i) => (
                <li key={i}>
                  <strong>{nameOf(pack, a.id || '')}</strong>
                  {a.stance_label && <span className="tag">{a.stance_label}</span>}
                  {a.intensity != null && <span className="tag">mức {a.intensity}/3</span>}
                  <div className="muted">{[a.toward && `hướng về ${nameOf(pack, a.toward)}`, a.drive_kind, a.source, a.escalated && `R3: ${a.escalated}`].filter(Boolean).join(' · ')}</div>
                  {a.drive_text && <div className="muted">{String(a.drive_text).slice(0, 220)}</div>}
                </li>
              ))}
            </ul>
          )}
        </details>
      )}

      {m.reasoning && (
        <details className="dbg-sec" open={live}>
          <summary>Thinking{u.reasoning_tokens ? ` · ${u.reasoning_tokens} token` : ''}{live ? ' (đang nghĩ)' : ''}</summary>
          <pre className="dbg-pre">{m.reasoning}</pre>
        </details>
      )}

      {(total != null || Object.values(models).some(Boolean)) && (
        <details className="dbg-sec">
          <summary>Model & chi phí{total != null ? ` · ${usd(total)}` : ''}</summary>
          <table className="dbg-tbl">
            <tbody>
              {PARTS.filter(([k]) => models[k] || Number(partCost(k)) > 0).map(([k, label]) => (
                <tr key={k}><th>{label}</th><td>{models[k] || '—'}</td><td>{partCost(k) != null ? usd(partCost(k)) : '—'}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="muted dbg-note">
            {[u.provider && `Nhà cung cấp: ${u.provider}`, wr.used === 'fallback' && `Writer đã chuyển dự phòng (${wr.reason || (wr.auto ? 'tự động' : 'chuyển tay')}), model chính ${wr.primary_model}`,
              u.request_budget && `LLM ${u.request_budget.llm_calls}/${u.request_budget.llm_limit} lượt gọi`,
              vm.embedding && `Embedding ${vm.embedding.calls || 0} gọi · cache ${vm.embedding.cache_hits || 0}/${(vm.embedding.cache_hits || 0) + (vm.embedding.cache_misses || 0)}`,
              cacheLine(u).replace(/ · $/, '')].filter(Boolean).join(' · ')}
          </p>
        </details>
      )}
    </div>
  );
}
