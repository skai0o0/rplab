import type { Pack, SimState } from '../types';
import { castIds, formatClock, formatDate, nameOf, placeName, presentHere, userLocation } from '../world';
import { Avatar } from './Bubbles';

const MOOD: Record<string, string> = { normal: 'Bình thường', happy: 'Vui', anxious: 'Lo lắng', angry: 'Bực bội', sad: 'Buồn' };
const VIBE: Record<string, string> = {
  relaxed: 'Thư giãn', lively: 'Sôi nổi', awkward: 'Ngượng ngùng', sensual: 'Ám muội',
  dramatic: 'Kịch tính', conflict: 'Xung đột', intimate: 'Thân mật', shock: 'Chấn động',
};

function Meter({ label, value, tone }: { label: string; value: number; tone?: 'warn' }) {
  const v = Math.max(0, Math.min(100, Math.round(value)));
  return (
    <div className="cd-meter">
      <span>{label}</span>
      <span className="cd-bar" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={v} aria-label={label}>
        <span className={tone === 'warn' ? 'warn' : ''} style={{ width: `${v}%` }} />
      </span>
      <b>{v}</b>
    </div>
  );
}

/** Live stats of every character in the session: where, mood, doing what, how they see the player. */
export function CastDashboard({ pack, state }: { pack: Pack | null; state: SimState | null }) {
  if (!pack || !state) return <p className="muted cd-empty">Chọn một phiên để xem nhân vật.</p>;
  const st = state as any;
  const here = new Set(presentHere(pack, state));
  const ids = castIds(pack).sort((a, b) => Number(here.has(b)) - Number(here.has(a)));
  const edges = st.relationships?.edges || (pack as any).relationships?.edges || {};
  const tension = Math.max(0, Math.min(4, Number(st.tension ?? st.do_cang ?? 1) || 0));
  const vibe = st.scene_vibe ? VIBE[st.scene_vibe] || st.scene_vibe : '';

  return (
    <div className="cd">
      <div className="cd-scene">
        <div><strong>{formatClock(state.clock)}</strong> <span className="muted">{formatDate(state.clock)}</span></div>
        <div className="muted">{placeName(pack, state, userLocation(state))}{vibe ? ` · ${vibe}` : ''}</div>
        <div className="cd-tension" aria-label={`Độ căng ${tension}/4`}>
          <span className="muted">Độ căng</span>
          {[0, 1, 2, 3].map(i => <i key={i} className={i < tension ? 'on' : ''} />)}
        </div>
      </div>
      <ul className="cd-list">
        {ids.map(id => {
          const e: any = state.entities?.[id] || {};
          const ch: any = pack.characters?.[id] || {};
          const rel = edges[id]?.user;
          const mood = e.mood || 'normal';
          const outfit = e.outfit ? ch.appearance?.outfits?.[e.outfit] || e.outfit : '';
          const where = e.transit ? `Đang tới ${placeName(pack, state, e.transit.to)}` : here.has(id) ? 'Ở cạnh bạn' : placeName(pack, state, e.location_id);
          const phys = Object.entries(e.physical_state || {}).filter(([, v]) => v !== null && v !== '' && v !== false);
          return (
            <li key={id} className={`cd-card ${here.has(id) ? 'near' : ''}`}>
              <div className="cd-head">
                <Avatar pack={pack} id={id} size={36} />
                <div className="cd-name">
                  <strong>{nameOf(pack, id)}</strong>
                  <span className="muted">{where}</span>
                </div>
                <span className={`cd-mood mood-${mood}`}>{MOOD[mood] || mood}{e.mood_intensity > 1 ? ` ×${e.mood_intensity}` : ''}</span>
              </div>
              {e.activity && <p className="cd-line"><span className="muted">Đang làm</span> {e.activity}</p>}
              {outfit && <p className="cd-line cd-clamp" title={String(outfit)}><span className="muted">Trang phục</span> {String(outfit)}</p>}
              {phys.length > 0 && <div className="cd-chips">{phys.map(([k, v]) => <span key={k}>{v === true ? k : `${k}: ${String(v)}`}</span>)}</div>}
              {rel && (
                <div className="cd-rel">
                  {rel.tag && <p className="cd-line"><span className="muted">Với bạn</span> {rel.tag}</p>}
                  <Meter label="Thân thiết" value={rel.level ?? 50} />
                  <Meter label="Tin tưởng" value={rel.trust ?? 50} />
                  <Meter label="Va chạm" value={rel.friction ?? 0} tone="warn" />
                  {rel.default?.self && <p className="cd-line muted">Xưng “{rel.default.self}”, gọi bạn “{rel.default.call}”</p>}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
