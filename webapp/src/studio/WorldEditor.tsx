/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { api, type LibraryItemMeta, type VerifyIssue } from '../api';
import { IconBook, IconChevron, IconDownload, IconPlus, IconRegen, IconTrash, IconUpload, IconWand } from '../components/Icons';
import { Area, Check, ListField, Select, Text } from '../editor/fields';
import {
  addChar, BARRIER_OPTIONS, blankCast, charName, deleteChar, deleteLocation, issues, normalize,
  renameChar, renameLocation, slug, TENSION, uniq, type World,
} from '../editor/model';
import { hueOf, initials } from '../world';
import { CharEditor } from './CharEditor';

export type WorldSection = 'general' | 'places' | 'chars' | 'opening' | 'lore' | 'rel';
const SECTIONS: [WorldSection, string][] = [
  ['general', 'Chung'], ['places', 'Địa điểm'], ['chars', 'Nhân vật'],
  ['opening', 'Mở đầu'], ['lore', 'Lore'], ['rel', 'Quan hệ'],
];
const SCHEDULE_SLOTS: [string, string][] = [
  ['morning', 'Sáng (7h)'], ['afternoon', 'Chiều (13h)'], ['evening', 'Tối (18h)'], ['night', 'Đêm (22h)'],
];
const OVERRIDES: [string, string][] = [
  ['private', 'Riêng tư'], ['public_formal', 'Nơi đông người'], ['tense', 'Lúc căng thẳng'],
];
const LAW_KINDS: [string, string][] = [
  ['location_access', 'Giới hạn địa điểm (location_access)'],
  ['curfew', 'Giới nghiêm theo giờ (curfew)'],
  ['channel_ban', 'Cấm kênh liên lạc (channel_ban)'],
];
const LAW_ENFORCEMENTS: [string, string][] = [
  ['block', 'Chặn cứng (block)'],
  ['violation', 'Ghi vi phạm để xử lý (violation)'],
];

type Edit = (fn: (w: World) => void) => void;

function download(obj: unknown, name: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function IdField({ label, value, onCommit }: { label: string; value: string; onCommit: (v: string) => void }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  const commit = () => { if (v.trim() && v !== value) onCommit(v); else setV(value); };
  return (
    <label className="ed-field">
      <span>{label}</span>
      <input
        value={v}
        onChange={e => setV(e.target.value)}
        onBlur={commit}
        onKeyDown={e => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
      />
      <small>Chỉ a-z, 0-9, _. Đổi id sẽ tự sửa mọi chỗ đang trỏ tới nó.</small>
    </label>
  );
}

function Card({ children, onDelete, title }: { children: React.ReactNode; onDelete?: () => void; title?: React.ReactNode }) {
  return (
    <motion.div
      layout="position"
      className="ed-card"
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ type: 'spring', stiffness: 420, damping: 34 }}
    >
      {(title || onDelete) && (
        <div className="ed-card-head">
          <strong>{title}</strong>
          {onDelete && (
            <button type="button" className="icon-btn danger" onClick={onDelete} aria-label="Xóa">
              <IconTrash size={17} />
            </button>
          )}
        </div>
      )}
      {children}
    </motion.div>
  );
}

const locOptions = (w: World, empty: string): [string, string][] =>
  [['', empty], ...Object.entries(w.locations || {}).map(([k, v]: [string, any]) => [k, v.name || k] as [string, string])];

function General({ w, edit }: { w: World; edit: Edit }) {
  const laws = w.rules?.world_laws || { roles: {}, access_rules: [] };
  const rolesEntries = Object.entries(laws.roles || {}) as [string, any][];
  const accessRules: any[] = Array.isArray(laws.access_rules) ? laws.access_rules : [];
  const [newRoleId, setNewRoleId] = useState('');

  const ensureLaws = (x: World) => {
    x.rules = x.rules || { writing_style: '', world_rules: [] };
    x.rules.world_laws = x.rules.world_laws || { roles: {}, access_rules: [] };
    x.rules.world_laws.roles = x.rules.world_laws.roles || {};
    x.rules.world_laws.access_rules = x.rules.world_laws.access_rules || [];
    return x.rules.world_laws;
  };
  const cleanupLawsIfEmpty = (x: World) => {
    const wl = x.rules?.world_laws;
    if (wl && !Object.keys(wl.roles || {}).length && !(wl.access_rules || []).length) {
      delete x.rules.world_laws;
    }
  };

  return (
    <>
      <div className="ed-grid">
        <Text label="Tên thế giới" value={w.meta.name} onChange={v => edit(x => { x.meta.name = v; x.id = slug(v); })} />
        <Text label="Thể loại" value={w.meta.genre} onChange={v => edit(x => { x.meta.genre = v; })} />
      </div>
      <Area
        label={`Văn phong (${String(w.rules.writing_style || '').length}/500)`}
        rows={4}
        value={w.rules.writing_style}
        onChange={v => edit(x => { x.rules.writing_style = v; })}
        hint="Quy chuẩn viết chung cho mọi nhân vật (≤ 500 ký tự)."
      />
      <ListField label="Luật thế giới" hint="Mỗi dòng một luật." value={w.rules.world_rules} onChange={v => edit(x => { x.rules.world_rules = v; })} />

      <details className="ed-more">
        <summary>Luật cứng & Vai vế (World Laws): {rolesEntries.length} vai · {accessRules.length} luật</summary>
        <div className="st-subblock">
          <p className="muted">Khai báo vai vế (vd: guard, prisoner, student) và luật kiểm tra bằng engine (cửa khóa, giới nghiêm, cấm điện thoại).</p>
          {rolesEntries.map(([rid, role]) => (
            <div key={rid} className="ed-grid st-adj-row">
              <Text label={`Vai: ${rid}`} value={role?.label || rid} onChange={v => edit(x => { ensureLaws(x).roles[rid] = { ...role, label: v }; })} />
              <Text
                label="Quyền hạn (số)"
                type="number"
                value={role?.authority ?? 0}
                onChange={v => edit(x => { ensureLaws(x).roles[rid] = { ...role, authority: +v || 0 }; })}
              />
              <button
                type="button"
                className="icon-btn danger"
                aria-label="Xóa vai"
                onClick={() => edit(x => { delete ensureLaws(x).roles[rid]; cleanupLawsIfEmpty(x); })}
              >
                <IconTrash size={15} />
              </button>
            </div>
          ))}
          <div className="ed-inline">
            <input
              value={newRoleId}
              onChange={e => setNewRoleId(e.target.value)}
              placeholder="ID vai mới (vd: guard)"
              aria-label="ID vai mới"
            />
            <button
              type="button"
              disabled={!newRoleId.trim()}
              onClick={() => {
                const rid = slug(newRoleId);
                edit(x => {
                  const wl = ensureLaws(x);
                  if (!wl.roles[rid]) wl.roles[rid] = { label: newRoleId.trim(), authority: 0, enforces: [] };
                });
                setNewRoleId('');
              }}
            >
              <IconPlus size={14} /> Thêm vai
            </button>
          </div>
        </div>

        <div className="st-subblock">
          {accessRules.map((rule, ri) => (
            <Card
              key={rule.id || ri}
              title={rule.label || rule.id || `Luật ${ri + 1}`}
              onDelete={() => edit(x => { ensureLaws(x).access_rules.splice(ri, 1); cleanupLawsIfEmpty(x); })}
            >
              <div className="ed-grid">
                <Text label="Tên luật" value={rule.label || ''} onChange={v => edit(x => { ensureLaws(x).access_rules[ri].label = v; })} />
                <Select label="Loại luật" value={rule.kind || 'location_access'} options={LAW_KINDS} onChange={v => edit(x => { ensureLaws(x).access_rules[ri].kind = v; })} />
                <Select label="Mức cưỡng chế" value={rule.enforcement || 'block'} options={LAW_ENFORCEMENTS} onChange={v => edit(x => { ensureLaws(x).access_rules[ri].enforcement = v; })} />
                <ListField
                  label="Địa điểm áp dụng (id)"
                  sep=","
                  hint="Để trống = toàn thế giới."
                  value={rule.locations || []}
                  onChange={v => edit(x => { ensureLaws(x).access_rules[ri].locations = v; })}
                />
              </div>
              {rule.kind === 'channel_ban' && (
                <ListField
                  label="Kênh bị cấm"
                  sep=","
                  hint="Gõ phone để cấm toàn bộ nhắn/gọi, hoặc remote_dm, voice_call..."
                  value={rule.channels || []}
                  onChange={v => edit(x => { ensureLaws(x).access_rules[ri].channels = v; })}
                />
              )}
              <div className="ed-grid">
                <ListField label="Vai được miễn trừ (allow_roles)" sep="," value={rule.allow_roles || []} onChange={v => edit(x => { ensureLaws(x).access_rules[ri].allow_roles = v; })} />
                <ListField label="Chỉ áp dụng cho vai (deny_roles)" sep="," hint="Để trống = áp dụng mọi người trừ allow_roles." value={rule.deny_roles || []} onChange={v => edit(x => { ensureLaws(x).access_rules[ri].deny_roles = v; })} />
                <ListField label="Vai giữ trật tự (enforcers)" sep="," value={rule.enforcers || []} onChange={v => edit(x => { ensureLaws(x).access_rules[ri].enforcers = v; })} />
                <div className="ed-grid">
                  <Text
                    label="Giờ bắt đầu (0–24)"
                    type="number"
                    value={Array.isArray(rule.hours) ? rule.hours[0] : ''}
                    onChange={v => edit(x => {
                      const ar = ensureLaws(x).access_rules[ri];
                      if (v === '' && (!Array.isArray(ar.hours) || ar.hours[1] === undefined)) { ar.hours = null; return; }
                      const cur = Array.isArray(ar.hours) ? ar.hours : [22, 6];
                      ar.hours = v === '' ? null : [Math.max(0, Math.min(24, +v || 0)), cur[1] ?? 6];
                    })}
                  />
                  <Text
                    label="Giờ kết thúc (0–24)"
                    type="number"
                    value={Array.isArray(rule.hours) ? rule.hours[1] : ''}
                    onChange={v => edit(x => {
                      const ar = ensureLaws(x).access_rules[ri];
                      if (v === '' && (!Array.isArray(ar.hours) || ar.hours[0] === undefined)) { ar.hours = null; return; }
                      const cur = Array.isArray(ar.hours) ? ar.hours : [22, 6];
                      ar.hours = v === '' ? null : [cur[0] ?? 22, Math.max(0, Math.min(24, +v || 0))];
                    })}
                  />
                </div>
              </div>
            </Card>
          ))}
          <button
            type="button"
            className="ed-link"
            onClick={() => edit(x => {
              const wl = ensureLaws(x);
              wl.access_rules.push({
                id: uniq('law', wl.access_rules.map((r: any) => r.id)),
                kind: 'location_access',
                label: 'Luật mới',
                locations: [],
                channels: [],
                allow_roles: [],
                deny_roles: [],
                hours: null,
                enforcement: 'block',
                enforcers: [],
              });
            })}
          >
            <IconPlus size={14} /> Thêm luật cứng
          </button>
        </div>
      </details>

      <h3>Người chơi mặc định</h3>
      <div className="ed-grid">
        <Text label="Tên người chơi" value={w.user.name} onChange={v => edit(x => { x.user.name = v; })} />
        <ListField label="Tên gọi khác" sep="," hint="Cách nhau bằng dấu phẩy." value={w.user.aliases} onChange={v => edit(x => { x.user.aliases = v; })} />
        <Text
          label="Vai vế / phe của người chơi (tùy chọn)"
          value={Array.isArray(w.user.social_role) ? w.user.social_role.join(', ') : (w.user.social_role || '')}
          onChange={v => edit(x => { x.user.social_role = v; })}
          hint="Khớp với ID vai trong Luật cứng (vd: student, prisoner)."
        />
      </div>
      <Area label="Persona người chơi" value={w.user.persona} onChange={v => edit(x => { x.user.persona = v; })} />
    </>
  );
}

function Places({ w, edit }: { w: World; edit: Edit }) {
  const ids = Object.keys(w.locations);
  const depth = (id: string, seen = new Set<string>()): number => {
    const p = w.locations[id]?.parent;
    if (!p || !w.locations[p] || seen.has(p)) return 0;
    seen.add(p);
    return 1 + depth(p, seen);
  };
  const order: string[] = [];
  const visit = (id: string) => { order.push(id); ids.filter(k => w.locations[k].parent === id).forEach(visit); };
  ids.filter(k => !w.locations[k].parent || !w.locations[w.locations[k].parent]).forEach(visit);
  ids.filter(k => !order.includes(k)).forEach(k => order.push(k));

  const add = (parent: string | null) => edit(x => {
    const nid = uniq('dia_diem', Object.keys(x.locations));
    x.locations[nid] = { name: 'Địa điểm mới', parent, desc: '', tags: ['indoor'], travel_min: parent ? 1 : 5, lore_ids: [] };
  });

  return (
    <>
      <p className="muted">Cần đúng 1 nơi gốc (parent null). Nhãn gợi ý: indoor, outdoor, public, private_possible (tránh gắn cả public lẫn private_possible).</p>
      {order.map(id => {
        const node = w.locations[id];
        const adjacent: { to: string; barrier?: string }[] = Array.isArray(node.adjacent) ? node.adjacent : [];
        const routes: { to: string; travel_min?: number }[] = Array.isArray(node.routes) ? node.routes : [];
        const otherLocs = locOptions(w, '(chọn nơi)').filter(([k]) => k !== id);
        return (
          <div key={id} style={{ marginLeft: Math.min(depth(id), 4) * 14 }}>
            <Card
              title={`${node.name || id} (${id})`}
              onDelete={() => {
                if (confirm(`Xóa "${node.name || id}"? Các nơi con sẽ chuyển lên nơi cha.`)) edit(x => deleteLocation(x, id));
              }}
            >
              <div className="ed-grid">
                <Text label="Tên hiển thị" value={node.name} onChange={v => edit(x => { x.locations[id].name = v; })} />
                <IdField label="id" value={id} onCommit={v => edit(x => { renameLocation(x, id, v); })} />
                <Select
                  label="Nơi cha"
                  value={node.parent || ''}
                  options={locOptions(w, '(gốc)').filter(([k]) => k !== id)}
                  onChange={v => edit(x => { x.locations[id].parent = v || null; })}
                />
                <Text
                  label="Phút đi từ nơi cha"
                  type="number"
                  value={node.travel_min ?? 0}
                  onChange={v => edit(x => { x.locations[id].travel_min = +v || 0; })}
                />
              </div>
              <ListField label="Nhãn" sep="," value={node.tags} onChange={v => edit(x => { x.locations[id].tags = v; })} />
              <ListField label="lore_ids" sep="," value={node.lore_ids} onChange={v => edit(x => { x.locations[id].lore_ids = v; })} />
              <Area label="Mô tả" rows={2} value={node.desc} onChange={v => edit(x => { x.locations[id].desc = v; })} />
              <details className="ed-more">
                <summary>Liên kết không gian: {adjacent.length} sát vách · {routes.length} tuyến đường</summary>
                <div className="st-subblock">
                  <p className="muted">Sát vách (nghe lén / chắn âm thanh qua barrier):</p>
                  {adjacent.map((adj, ai) => (
                    <div key={ai} className="ed-grid st-adj-row">
                      <Select
                        label="Phòng cạnh"
                        value={adj.to || ''}
                        options={otherLocs}
                        onChange={v => edit(x => { x.locations[id].adjacent[ai] = { ...adj, to: v }; })}
                      />
                      <Select
                        label="Vật cản (barrier)"
                        value={adj.barrier || ''}
                        options={BARRIER_OPTIONS}
                        onChange={v => edit(x => { x.locations[id].adjacent[ai] = { ...adj, barrier: v || undefined }; })}
                      />
                      <button
                        type="button"
                        className="icon-btn danger"
                        aria-label="Xóa sát vách"
                        onClick={() => edit(x => { x.locations[id].adjacent.splice(ai, 1); })}
                      >
                        <IconTrash size={15} />
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="ed-link"
                    onClick={() => edit(x => {
                      x.locations[id].adjacent = [...(x.locations[id].adjacent || []), { to: otherLocs[1]?.[0] || '', barrier: 'thin_wall' }];
                    })}
                  >
                    <IconPlus size={14} /> Thêm phòng sát vách
                  </button>
                </div>
                <div className="st-subblock">
                  <p className="muted">Tuyến đường tắt (routes):</p>
                  {routes.map((rt, ri) => (
                    <div key={ri} className="ed-grid st-adj-row">
                      <Select
                        label="Đi tới"
                        value={rt.to || ''}
                        options={otherLocs}
                        onChange={v => edit(x => { x.locations[id].routes[ri] = { ...rt, to: v }; })}
                      />
                      <Text
                        label="Số phút"
                        type="number"
                        value={rt.travel_min ?? 3}
                        onChange={v => edit(x => { x.locations[id].routes[ri] = { ...rt, travel_min: +v || 1 }; })}
                      />
                      <button
                        type="button"
                        className="icon-btn danger"
                        aria-label="Xóa tuyến"
                        onClick={() => edit(x => { x.locations[id].routes.splice(ri, 1); })}
                      >
                        <IconTrash size={15} />
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="ed-link"
                    onClick={() => edit(x => {
                      x.locations[id].routes = [...(x.locations[id].routes || []), { to: otherLocs[1]?.[0] || '', travel_min: 3 }];
                    })}
                  >
                    <IconPlus size={14} /> Thêm tuyến đường
                  </button>
                </div>
              </details>
              <button type="button" className="ed-link" onClick={() => add(id)}><IconPlus size={15} /> Thêm nơi con</button>
            </Card>
          </div>
        );
      })}
      <button type="button" className="ed-add" onClick={() => add(null)}><IconPlus size={17} /> Thêm địa điểm gốc</button>
    </>
  );
}

function Lore({ w, edit }: { w: World; edit: Edit }) {
  return (
    <>
      <p className="muted">constant: luôn có trong Zone 1. keyword: bật khi gặp từ khóa. director: đạo diễn chọn theo ngữ cảnh.</p>
      {w.lore.map((e: any, i: number) => (
        <Card key={e.id || i} title={e.title || 'Mục lore'} onDelete={() => edit(x => { x.lore.splice(i, 1); })}>
          <div className="ed-grid">
            <Text
              label="Tiêu đề"
              value={e.title}
              onChange={v => edit(x => {
                const it = x.lore[i];
                it.title = v;
                it.id = uniq(slug(v), x.lore.filter((o: any) => o !== it).map((o: any) => o.id));
              })}
            />
            <Select
              label="Cách bật"
              value={e.activation || 'director'}
              options={[['constant', 'constant'], ['keyword', 'keyword'], ['director', 'director']]}
              onChange={v => edit(x => { x.lore[i].activation = v; })}
            />
          </div>
          {(e.activation || 'director') === 'keyword' && (
            <ListField label="Từ khóa" sep="," value={e.keys} onChange={v => edit(x => { x.lore[i].keys = v; })} />
          )}
          {(e.activation || 'director') === 'director' && (
            <Text label="Khi nào dùng" value={e.when} onChange={v => edit(x => { x.lore[i].when = v; })} />
          )}
          <Area label="Nội dung" value={e.content} onChange={v => edit(x => { x.lore[i].content = v; })} />
        </Card>
      ))}
      <button
        type="button"
        className="ed-add"
        onClick={() => edit(x => {
          x.lore.push({ id: uniq('lore', x.lore.map((o: any) => o.id)), title: '', activation: 'keyword', keys: [], when: '', content: '' });
        })}
      >
        <IconPlus size={17} /> Thêm mục lore
      </button>
    </>
  );
}

function Opening({ w, edit }: { w: World; edit: Edit }) {
  const op = w.opening;
  const st = w.clock.start;
  const num = (k: string, fallback: number) => (v: string) => edit(x => { x.clock.start[k] = v === '' ? fallback : +v; });
  return (
    <>
      <h3>Đồng hồ</h3>
      <div className="ed-grid ed-grid-6">
        <Select
          label="Chế độ"
          value={w.clock.mode}
          options={[['calendar', 'Lịch'], ['day_counter', 'Đếm ngày'], ['timeless', 'Không thời gian']]}
          onChange={v => edit(x => { x.clock.mode = v; })}
        />
        <Text label="Năm" type="number" value={st.year} onChange={num('year', 2027)} />
        <Text label="Tháng" type="number" value={st.month} onChange={num('month', 1)} />
        <Text label="Ngày" type="number" value={st.day} onChange={num('day', 1)} />
        <Text label="Giờ" type="number" value={st.hour} onChange={num('hour', 0)} />
        <Text label="Phút" type="number" value={st.minute} onChange={num('minute', 0)} />
      </div>
      <h3>Cảnh mở đầu</h3>
      <Area label="Lời dẫn mở đầu" rows={5} value={op.narration} onChange={v => edit(x => { x.opening.narration = v; })} />
      <div className="ed-grid">
        <Select label="Người chơi bắt đầu ở" value={op.user_start_location} options={locOptions(w, '(chọn)')} onChange={v => edit(x => { x.opening.user_start_location = v; })} />
        <Select label="Độ căng" value={op.tension} options={TENSION.map((t, i) => [String(i), `${i} · ${t}`])} onChange={v => edit(x => { x.opening.tension = +v; })} />
        <Select
          label="Kênh"
          value={op.channel_type}
          options={[['in_person', 'Gặp trực tiếp'], ['dm_text', 'Nhắn riêng'], ['group_text', 'Nhắn nhóm']]}
          onChange={v => edit(x => { x.opening.channel_type = v; })}
        />
      </div>
      <h3>Sự kiện có sẵn trước lượt 1</h3>
      <p className="muted">Dưới 25 từ. Ghi vào trí nhớ của những người trong "Ai biết" (all = mọi người).</p>
      {w.initial_facts.map((f: any, i: number) => (
        <Card key={f.id || i} onDelete={() => edit(x => { x.initial_facts.splice(i, 1); })} title={`Sự kiện ${i + 1}`}>
          <Area label="Nội dung" rows={2} value={f.text} onChange={v => edit(x => { x.initial_facts[i].text = v; })} />
          <div className="ed-grid">
            <ListField label="Ai biết (id)" sep="," value={f.known_by} onChange={v => edit(x => { x.initial_facts[i].known_by = v; })} />
            <ListField label="Từ khóa" sep="," value={f.keywords} onChange={v => edit(x => { x.initial_facts[i].keywords = v; })} />
          </div>
        </Card>
      ))}
      <button
        type="button"
        className="ed-add"
        onClick={() => edit(x => {
          x.initial_facts.push({
            id: uniq('fact_init', x.initial_facts.map((o: any) => o.id)),
            time: 'trước mở đầu',
            text: '',
            entities: ['user'],
            known_by: ['all'],
            keywords: [],
            status: 'active',
          });
        })}
      >
        <IconPlus size={17} /> Thêm sự kiện
      </button>
    </>
  );
}

function CharList({
  w,
  edit,
  onOpen,
  onImport,
  libraryChars,
}: {
  w: World;
  edit: Edit;
  onOpen: (i: number) => void;
  onImport: () => void;
  libraryChars: LibraryItemMeta[];
}) {
  const [name, setName] = useState('');
  const [pickerOpen, setPickerOpen] = useState(false);
  const [schedBusy, setSchedBusy] = useState(false);
  const [schedPreview, setSchedPreview] = useState<Record<string, any> | null>(null);
  const [schedMsg, setSchedMsg] = useState('');
  const bad = issues(w);
  const libById = new Map(libraryChars.map(c => [c.id, c]));

  const create = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    let idx = 0;
    edit(x => { idx = addChar(x, name); });
    setName('');
    onOpen(idx);
  };

  const pullCard = async (meta: LibraryItemMeta) => {
    try {
      const full = await api.libraryGet(meta.id);
      const cardData = full.data;
      edit(x => {
        const baseId = slug(cardData.id || cardData.meta?.name || meta.name);
        const cid = uniq(baseId, x.cast.map((c: any) => c.char_id));
        x.characters[cid] = { ...cardData, id: cid };
        x.cast.push({
          ...blankCast(cid),
          role_in_world: cardData.core?.one_liner || '',
          source_card_id: meta.id,
          source_card_version: meta.version,
        });
        Object.assign(x, normalize(x));
      });
      setPickerOpen(false);
    } catch (e) {
      setSchedMsg((e as Error).message);
    }
  };

  const syncCard = async (castIdx: number, sourceId: string) => {
    try {
      const full = await api.libraryGet(sourceId);
      edit(x => {
        const entry = x.cast[castIdx];
        if (!entry) return;
        const cid = entry.char_id;
        x.characters[cid] = { ...full.data, id: cid };
        entry.source_card_version = full.version;
      });
    } catch (e) {
      setSchedMsg((e as Error).message);
    }
  };

  const runSuggestSchedule = async () => {
    setSchedBusy(true);
    setSchedMsg('');
    setSchedPreview(null);
    try {
      const r = await api.creatorAssist({ action: 'suggest_schedule', kind: 'world', data: w });
      setSchedPreview((r.cast as Record<string, any>) || {});
      if (r.cost) setSchedMsg(`Chi phí gợi ý lịch: $${Number(r.cost).toFixed(4)}`);
    } catch (e) {
      setSchedMsg((e as Error).message);
    } finally {
      setSchedBusy(false);
    }
  };

  const applySchedulePreview = () => {
    if (!schedPreview) return;
    edit(x => {
      for (const c of x.cast) {
        const sug = schedPreview[c.char_id];
        if (!sug) continue;
        if (sug.start_location) c.start_location = sug.start_location;
        if (sug.schedule_hint && Object.keys(sug.schedule_hint).length) c.schedule_hint = sug.schedule_hint;
      }
    });
    setSchedPreview(null);
    setSchedMsg('Đã áp dụng lịch sinh hoạt gợi ý.');
  };

  return (
    <>
      <div className="row-actions st-char-tools">
        <button type="button" onClick={() => setPickerOpen(v => !v)}>
          <IconBook size={15} /> Chọn từ Thư viện Card ({libraryChars.length})
        </button>
        {w.cast.length > 0 && Object.keys(w.locations).length > 0 && (
          <button type="button" disabled={schedBusy} onClick={runSuggestSchedule}>
            <IconWand size={15} /> {schedBusy ? 'Đang gợi ý…' : 'AI gợi ý lịch'}
          </button>
        )}
      </div>

      {pickerOpen && (
        <div className="ed-card st-picker">
          <div className="ed-card-head">
            <strong>Kéo nhân vật từ Thư viện vào thế giới này</strong>
            <button type="button" className="ed-link" onClick={() => setPickerOpen(false)}>Đóng</button>
          </div>
          {!libraryChars.length && <p className="muted">Thư viện chưa có Card nào. Tạo Card trước hoặc thêm trực tiếp bên dưới.</p>}
          <ul className="st-pick-list">
            {libraryChars.map(c => (
              <li key={c.id}>
                <button type="button" onClick={() => pullCard(c)}>
                  {c.avatar
                    ? <img className="avatar" src={c.avatar} alt="" style={{ width: 32, height: 32 }} />
                    : <span className="avatar avatar-text" style={{ width: 32, height: 32, ['--hue' as any]: hueOf(c.slug || c.id) }}>{initials(c.name)}</span>}
                  <span className="ed-char-text">
                    <strong>{c.name} <small className="muted">v{c.version}</small></strong>
                    <span className="muted">{c.summary || c.dialect || c.slug}</span>
                  </span>
                  <IconPlus size={16} />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {schedPreview && (
        <div className="ed-card st-diff">
          <div className="ed-card-head">
            <strong>Xem trước lịch gợi ý</strong>
            <div className="row-actions">
              <button type="button" className="primary" onClick={applySchedulePreview}>Áp dụng</button>
              <button type="button" onClick={() => setSchedPreview(null)}>Bỏ qua</button>
            </div>
          </div>
          <ul className="st-diff-list">
            {Object.entries(schedPreview).map(([cid, sug]: [string, any]) => (
              <li key={cid}>
                <strong>{charName(w, cid)}:</strong> đầu ở <code>{sug.start_location || '—'}</code>
                {sug.schedule_hint && Object.keys(sug.schedule_hint).length > 0 && (
                  <> · {Object.entries(sug.schedule_hint).map(([s, l]) => `${s}→${l}`).join(', ')}</>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {schedMsg && <p className="muted">{schedMsg}</p>}

      <ul className="ed-chars">
        {w.cast.map((c: any, i: number) => {
          const ch = w.characters[c.char_id];
          const n = ch?.meta?.name || c.char_id;
          const errs = bad.filter(b => b.at === `char:${i}` && b.level === 'err').length;
          const srcMeta = c.source_card_id ? libById.get(c.source_card_id) : undefined;
          const hasNewer = srcMeta && srcMeta.version > (c.source_card_version || 1);
          return (
            <li key={c.char_id}>
              <div className="st-char-row">
                <button type="button" className="st-char-main" onClick={() => onOpen(i)}>
                  {ch?.meta?.avatar
                    ? <img className="avatar" src={ch.meta.avatar} alt="" style={{ width: 36, height: 36 }} />
                    : <span className="avatar avatar-text" style={{ width: 36, height: 36, ['--hue' as any]: hueOf(c.char_id) }}>{initials(n)}</span>}
                  <span className="ed-char-text">
                    <strong>{n}</strong>
                    <span className="muted">{ch?.core?.one_liner || c.role_in_world || 'Chưa có mô tả'}</span>
                  </span>
                  {errs > 0 && <span className="ed-badge" title={`${errs} lỗi`}>{errs}</span>}
                  <IconChevron size={16} />
                </button>
                {hasNewer && (
                  <button
                    type="button"
                    className="st-sync-btn"
                    title={`Card gốc đã lên v${srcMeta.version}`}
                    onClick={() => syncCard(i, srcMeta.id)}
                  >
                    <IconRegen size={14} /> Cập nhật v{srcMeta.version}
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ul>

      <form className="ed-inline" onSubmit={create}>
        <input value={name} onChange={e => setName(e.target.value)} placeholder="Tên nhân vật mới" aria-label="Tên nhân vật mới" />
        <button type="submit" className="primary" disabled={!name.trim()}><IconPlus size={16} /> Thêm</button>
      </form>
      <button type="button" className="ed-link" onClick={onImport}><IconUpload size={15} /> Nhập card nhân vật (char-v2, SillyTavern .json/.png)</button>
    </>
  );
}

function CharDetail({
  w,
  edit,
  i,
  onBack,
  issuesList,
}: {
  w: World;
  edit: Edit;
  i: number;
  onBack: () => void;
  issuesList: VerifyIssue[];
}) {
  const entry = w.cast[i];
  if (!entry) return null;
  const id = entry.char_id;
  const c = w.characters[id];
  const setC = (fn: (ch: any) => void) => edit(x => fn(x.characters[x.cast[i].char_id]));
  const setE = (fn: (en: any) => void) => edit(x => fn(x.cast[i]));
  const charIssues = issuesList.filter(it => it.at === `char:${i}`);

  return (
    <div key={id}>
      <div className="ed-detail-head">
        <button type="button" className="ed-link" onClick={onBack}><IconChevron size={15} /> Tất cả nhân vật</button>
        <div className="row-actions">
          <button type="button" onClick={() => download(c, `${id}.char-v2.json`)}><IconDownload size={16} /> Tải card</button>
          <button
            type="button"
            className="danger"
            onClick={() => { if (confirm(`Xóa ${c.meta.name || id}?`)) { edit(x => deleteChar(x, i)); onBack(); } }}
          >
            <IconTrash size={16} /> Xóa
          </button>
        </div>
      </div>

      <div className="ed-grid">
        <IdField label="ID trong thế giới" value={id} onCommit={v => edit(x => renameChar(x, i, v))} />
        <Text label="Vai trò trong thế giới" value={entry.role_in_world} onChange={v => setE(en => { en.role_in_world = v; })} />
        <Text
          label="Vai vế / phe trong thế giới"
          value={Array.isArray(entry.social_role) ? entry.social_role.join(', ') : (entry.social_role || '')}
          onChange={v => setE(en => { en.social_role = v; })}
          hint="Khớp với ID vai trong Luật cứng (vd: guard, student)."
        />
      </div>

      <h3>Vị trí, Mục tiêu & Lịch sinh hoạt</h3>
      <div className="ed-grid">
        <Select label="Bắt đầu ở" value={entry.start_location} options={locOptions(w, '(chọn)')} onChange={v => setE(en => { en.start_location = v; })} />
        <Area label="Mục tiêu chủ động (< 25 từ)" rows={2} value={entry.goal} onChange={v => setE(en => { en.goal = v; })} />
      </div>
      <div className="ed-grid ed-grid-4">
        {SCHEDULE_SLOTS.map(([slot, label]) => (
          <Select
            key={slot}
            label={label}
            value={entry.schedule_hint?.[slot] || ''}
            options={locOptions(w, '(ở yên)')}
            onChange={v => setE(en => {
              const sched = { ...(en.schedule_hint || {}) };
              if (v) sched[slot] = v; else delete sched[slot];
              if (Object.keys(sched).length) en.schedule_hint = sched; else delete en.schedule_hint;
            })}
          />
        ))}
      </div>
      <p className="muted">Lịch sinh hoạt: tới giờ đó nhân vật tự đi tới nơi đã chọn, kể cả khi đang ở cạnh người chơi.</p>

      <h3>Bí mật trong thế giới này</h3>
      {(entry.secrets || []).map((s: any, j: number) => (
        <Card key={s.id || j} title={`Bí mật ${j + 1}`} onDelete={() => setE(en => { en.secrets.splice(j, 1); })}>
          <Area label="Nội dung" rows={2} value={s.text} onChange={v => setE(en => { en.secrets[j].text = v; })} />
          <div className="ed-grid">
            <Text label="Lộ ra khi" value={s.reveal_when} onChange={v => setE(en => { en.secrets[j].reveal_when = v; })} />
            <ListField label="Ai biết (id)" sep="," value={s.known_by} onChange={v => setE(en => { en.secrets[j].known_by = v; })} />
          </div>
          <ListField label="Từ khóa" sep="," value={s.keywords} onChange={v => setE(en => { en.secrets[j].keywords = v; })} />
        </Card>
      ))}
      <button
        type="button"
        className="ed-add"
        onClick={() => setE(en => {
          en.secrets.push({ id: uniq(`sec_${en.char_id}`, en.secrets.map((o: any) => o.id)), text: '', known_by: [en.char_id], reveal_when: '', keywords: [] });
        })}
      >
        <IconPlus size={16} /> Thêm bí mật
      </button>

      <CharEditor c={c} onChange={setC} issues={charIssues} standalone={false} />
    </div>
  );
}

function Relations({ w, edit }: { w: World; edit: Edit }) {
  const ids: string[] = w.cast.map((c: any) => c.char_id);
  const [src, setSrc] = useState(ids[0] || '');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [diffEdges, setDiffEdges] = useState<Record<string, any> | null>(null);
  const from = ids.includes(src) ? src : ids[0];
  const targets = ['user', ...ids].filter(t => t !== from);

  const edgeOf = (t: string) => w.relationships.edges[from]?.[t] || null;
  const setEdge = (t: string, fn: (e: any) => void) => edit(x => {
    const e = x.relationships.edges[from]?.[t] || { tag: '', level: 50, default: { self: '', call: '', ref_3rd: charName(x, t) }, overrides: {} };
    fn(e);
    const empty = !String(e.tag || '').trim() && !(e.default?.self || e.default?.call) && !Object.keys(e.overrides || {}).length;
    if (empty) { if (x.relationships.edges[from]) delete x.relationships.edges[from][t]; }
    else (x.relationships.edges[from] ||= {})[t] = e;
  });

  const boot = async () => {
    setBusy(true);
    setMsg('');
    setDiffEdges(null);
    try {
      const r = await api.creatorAssist({ action: 'suggest_relations', kind: 'world', data: w });
      if (r.edges) setDiffEdges(r.edges as Record<string, any>);
      if (r.cost) setMsg(`Chi phí sinh quan hệ: $${Number(r.cost).toFixed(4)}`);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!ids.length) return <p className="muted">Thêm nhân vật trước.</p>;
  return (
    <>
      <p className="muted">Cặp nào để trống sẽ dùng cách xưng hô mặc định của nhân vật, hoặc được AI tự sinh khi tạo phiên.</p>
      <Check label="Tự sinh quan hệ còn thiếu khi tạo phiên" value={w.relationships.auto_bootstrap !== false} onChange={v => edit(x => { x.relationships.auto_bootstrap = v; })} />
      <div className="row-actions">
        <button type="button" onClick={boot} disabled={busy}><IconWand size={16} /> {busy ? 'Đang sinh…' : 'AI gợi ý quan hệ còn thiếu'}</button>
      </div>
      {msg && <p className="muted">{msg}</p>}

      <AnimatePresence>
        {diffEdges && (
          <motion.div
            className="ed-card st-diff"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ type: 'spring', stiffness: 420, damping: 34 }}
          >
            <div className="ed-card-head">
              <strong>Xem trước quan hệ AI đề xuất</strong>
              <div className="row-actions">
                <button
                  type="button"
                  className="primary"
                  onClick={() => {
                    edit(x => { x.relationships.edges = diffEdges; });
                    setDiffEdges(null);
                    setMsg('Đã áp dụng quan hệ mới.');
                  }}
                >
                  Áp dụng
                </button>
                <button type="button" onClick={() => setDiffEdges(null)}>Hủy</button>
              </div>
            </div>
            <ul className="st-diff-list">
              {Object.entries(diffEdges).flatMap(([a, row]) =>
                Object.entries((row as Record<string, any>) || {}).map(([b, e]: [string, any]) => (
                  <li key={`${a}-${b}`}>
                    <strong>{charName(w, a)} → {charName(w, b)}:</strong> {e.tag || '—'} · thân {e.level ?? 50} · {e.default?.self}/{e.default?.call}
                  </li>
                )),
              )}
            </ul>
          </motion.div>
        )}
      </AnimatePresence>

      <Select label="Quan hệ của" value={from} options={ids.map(id => [id, charName(w, id)] as [string, string])} onChange={setSrc} />
      {targets.map(t => {
        const e = edgeOf(t);
        return (
          <Card key={t} title={`${charName(w, from)} → ${charName(w, t)}`}>
            <div className="ed-grid ed-grid-4">
              <Text label="Quan hệ" placeholder="bạn thân, đồng nghiệp…" value={e?.tag || ''} onChange={v => setEdge(t, x => { x.tag = v; })} />
              <Text label="Mức thân (0–100)" type="number" value={e?.level ?? 50} onChange={v => setEdge(t, x => { x.level = v === '' ? 50 : Math.max(0, Math.min(100, +v)); })} />
              <Text label="Xưng" value={e?.default?.self || ''} onChange={v => setEdge(t, x => { x.default = { ...x.default, self: v, ref_3rd: charName(w, t) }; })} />
              <Text label="Gọi" value={e?.default?.call || ''} onChange={v => setEdge(t, x => { x.default = { ...x.default, call: v, ref_3rd: charName(w, t) }; })} />
            </div>
            <details className="ed-more">
              <summary>Xưng hô theo hoàn cảnh</summary>
              {OVERRIDES.map(([k, label]) => (
                <div key={k} className="ed-grid">
                  <Text
                    label={`${label}: xưng`}
                    value={e?.overrides?.[k]?.self || ''}
                    onChange={v => setEdge(t, x => {
                      const o = { ...(x.overrides?.[k] || {}), self: v };
                      x.overrides = { ...(x.overrides || {}) };
                      if (o.self || o.call) x.overrides[k] = o; else delete x.overrides[k];
                    })}
                  />
                  <Text
                    label={`${label}: gọi`}
                    value={e?.overrides?.[k]?.call || ''}
                    onChange={v => setEdge(t, x => {
                      const o = { ...(x.overrides?.[k] || {}), call: v };
                      x.overrides = { ...(x.overrides || {}) };
                      if (o.self || o.call) x.overrides[k] = o; else delete x.overrides[k];
                    })}
                  />
                </div>
              ))}
            </details>
          </Card>
        );
      })}
    </>
  );
}

export function WorldEditor({
  w,
  edit,
  section,
  charIdx,
  onNav,
  onImportChar,
  libraryChars,
  issuesList,
}: {
  w: World;
  edit: Edit;
  section: WorldSection;
  charIdx: number | null;
  onNav: (sec: WorldSection, cidx: number | null) => void;
  onImportChar: () => void;
  libraryChars: LibraryItemMeta[];
  issuesList: VerifyIssue[];
}) {
  const reduce = useReducedMotion();
  const navRef = useRef<HTMLElement>(null);

  useEffect(() => {
    navRef.current?.querySelector('button.on')?.scrollIntoView({ block: 'nearest', inline: 'center', behavior: reduce ? 'auto' : 'smooth' });
  }, [section, reduce]);

  const errCount = (s: WorldSection) =>
    issuesList.filter(x => x.level === 'err' && (s === 'chars' ? x.at.startsWith('char:') || x.at === 'chars' : x.at === s)).length;
  const fade = reduce ? { initial: { opacity: 0 }, animate: { opacity: 1 } } : { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 } };

  return (
    <div className="st-world-form">
      <nav ref={navRef} className="ed-nav" aria-label="Mục soạn thế giới">
        {SECTIONS.map(([s, label]) => (
          <button
            key={s}
            type="button"
            className={section === s ? 'on' : ''}
            onClick={() => onNav(s, null)}
            aria-current={section === s}
          >
            {label}
            {s === 'chars' && <span className="ed-count">{w.cast.length}</span>}
            {s === 'places' && <span className="ed-count">{Object.keys(w.locations).length}</span>}
            {errCount(s) > 0 && <span className="ed-badge">{errCount(s)}</span>}
            {section === s && <motion.span layoutId="st-world-pill" className="pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
          </button>
        ))}
      </nav>
      <AnimatePresence mode="wait" initial={false}>
        <motion.div key={`${section}-${charIdx ?? ''}`} {...fade} exit={{ opacity: 0 }} transition={{ duration: reduce ? 0.1 : 0.18 }}>
          {section === 'general' && <General w={w} edit={edit} />}
          {section === 'places' && <Places w={w} edit={edit} />}
          {section === 'chars' && (charIdx == null || !w.cast[charIdx]
            ? <CharList w={w} edit={edit} onOpen={idx => onNav('chars', idx)} onImport={onImportChar} libraryChars={libraryChars} />
            : <CharDetail w={w} edit={edit} i={charIdx} onBack={() => onNav('chars', null)} issuesList={issuesList} />)}
          {section === 'opening' && <Opening w={w} edit={edit} />}
          {section === 'lore' && <Lore w={w} edit={edit} />}
          {section === 'rel' && <Relations w={w} edit={edit} />}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
