/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { defaultCrop, loadImage, renderAvatar } from '../avatar';
import { AvatarPicker } from './AvatarPicker';
import { IconAlert, IconChevron, IconDownload, IconPlay, IconPlus, IconSpark, IconTrash, IconUpload } from '../components/Icons';
import type { Pack } from '../types';
import { hueOf, initials } from '../world';
import { Area, Check, ListField, Select, Text } from './fields';
import {
  addChar, blankCast, charName, deleteChar, deleteLocation, issues, normalize, renameChar, renameLocation,
  slug, TENSION, uniq, type World,
} from './model';

type Section = 'general' | 'places' | 'chars' | 'opening' | 'lore' | 'rel' | 'check';
const SECTIONS: [Section, string][] = [
  ['general', 'Chung'], ['places', 'Địa điểm'], ['chars', 'Nhân vật'], ['opening', 'Mở đầu'],
  ['lore', 'Lore'], ['rel', 'Quan hệ'], ['check', 'Kiểm tra'],
];

type Edit = (fn: (w: World) => void) => void;

function download(obj: unknown, name: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** An id input that only renames on blur/Enter, so references are rewritten once. */
function IdField({ label, value, onCommit }: { label: string; value: string; onCommit: (v: string) => void }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  const commit = () => { if (v.trim() && v !== value) onCommit(v); else setV(value); };
  return (
    <label className="ed-field">
      <span>{label}</span>
      <input value={v} onChange={e => setV(e.target.value)} onBlur={commit} onKeyDown={e => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />
      <small>Chỉ a-z, 0-9, _. Đổi id sẽ tự sửa mọi chỗ đang trỏ tới nó.</small>
    </label>
  );
}

function Card({ children, onDelete, title }: { children: React.ReactNode; onDelete?: () => void; title?: React.ReactNode }) {
  return (
    <motion.div layout="position" className="ed-card" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ type: 'spring', stiffness: 420, damping: 34 }}>
      {(title || onDelete) && (
        <div className="ed-card-head">
          <strong>{title}</strong>
          {onDelete && <button type="button" className="icon-btn danger" onClick={onDelete} aria-label="Xóa"><IconTrash size={17} /></button>}
        </div>
      )}
      {children}
    </motion.div>
  );
}

const AddButton = ({ label, onClick }: { label: string; onClick: () => void }) => (
  <button type="button" className="ed-add" onClick={onClick}><IconPlus size={17} /> {label}</button>
);

const locOptions = (w: World, empty: string): [string, string][] =>
  [['', empty], ...Object.entries(w.locations).map(([k, v]: [string, any]) => [k, v.name || k] as [string, string])];

/** The day slots of a cast entry's ``schedule_hint``: the engine moves the character at these hours. */
const SCHEDULE_SLOTS: [string, string][] = [['morning', 'Sáng (7h)'], ['afternoon', 'Chiều (13h)'], ['evening', 'Tối (18h)'], ['night', 'Đêm (22h)']];

// ---- sections -------------------------------------------------------------------------------
function General({ w, edit }: { w: World; edit: Edit }) {
  return (
    <>
      <div className="ed-grid">
        <Text label="Tên thế giới" value={w.meta.name} onChange={v => edit(x => { x.meta.name = v; x.id = slug(v); })} />
        <Text label="Thể loại" value={w.meta.genre} onChange={v => edit(x => { x.meta.genre = v; })} />
      </div>
      <Area label="Văn phong" rows={4} value={w.rules.writing_style} onChange={v => edit(x => { x.rules.writing_style = v; })}
        hint="Quy chuẩn viết chung cho mọi nhân vật." />
      <ListField label="Luật thế giới" hint="Mỗi dòng một luật." value={w.rules.world_rules} onChange={v => edit(x => { x.rules.world_rules = v; })} />
      <h3>Người chơi</h3>
      <div className="ed-grid">
        <Text label="Tên người chơi" value={w.user.name} onChange={v => edit(x => { x.user.name = v; })} />
        <ListField label="Tên gọi khác" sep="," hint="Cách nhau bằng dấu phẩy." value={w.user.aliases} onChange={v => edit(x => { x.user.aliases = v; })} />
      </div>
      <Area label="Persona người chơi" value={w.user.persona} onChange={v => edit(x => { x.user.persona = v; })} />
    </>
  );
}

function Places({ w, edit }: { w: World; edit: Edit }) {
  // parents before children, so the list reads like the tree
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
      <p className="muted">Mỗi nơi trỏ tới nơi cha để tạo cây. Nhãn thường dùng: indoor, outdoor, public, private_possible.</p>
      {order.map(id => {
        const node = w.locations[id];
        return (
          <div key={id} style={{ marginLeft: Math.min(depth(id), 4) * 14 }}>
            <Card title={node.name || id} onDelete={() => { if (confirm(`Xóa "${node.name || id}"? Các nơi con sẽ chuyển lên nơi cha.`)) edit(x => deleteLocation(x, id)); }}>
              <div className="ed-grid">
                <Text label="Tên hiển thị" value={node.name} onChange={v => edit(x => { x.locations[id].name = v; })} />
                <IdField label="id" value={id} onCommit={v => edit(x => { renameLocation(x, id, v); })} />
                <Select label="Nơi cha" value={node.parent || ''} options={locOptions(w, '(gốc)').filter(([k]) => k !== id)}
                  onChange={v => edit(x => { x.locations[id].parent = v || null; })} />
                <Text label="Phút đi từ nơi cha" type="number" value={node.travel_min ?? 0} onChange={v => edit(x => { x.locations[id].travel_min = +v || 0; })} />
              </div>
              <ListField label="Nhãn" sep="," value={node.tags} onChange={v => edit(x => { x.locations[id].tags = v; })} />
              <ListField label="lore_ids" sep="," value={node.lore_ids} onChange={v => edit(x => { x.locations[id].lore_ids = v; })} />
              <Area label="Mô tả" rows={2} value={node.desc} onChange={v => edit(x => { x.locations[id].desc = v; })} />
              <button type="button" className="ed-link" onClick={() => add(id)}><IconPlus size={15} /> Thêm nơi con</button>
            </Card>
          </div>
        );
      })}
      <AddButton label="Thêm địa điểm gốc" onClick={() => add(null)} />
    </>
  );
}

function Lore({ w, edit }: { w: World; edit: Edit }) {
  return (
    <>
      <p className="muted">constant: luôn có trong ngữ cảnh. keyword: bật khi gặp từ khóa. director: đạo diễn chọn theo ngữ cảnh.</p>
      {w.lore.map((e: any, i: number) => (
        <Card key={e.id || i} title={e.title || 'Mục lore'} onDelete={() => edit(x => { x.lore.splice(i, 1); })}>
          <div className="ed-grid">
            <Text label="Tiêu đề" value={e.title} onChange={v => edit(x => { const it = x.lore[i]; it.title = v; it.id = uniq(slug(v), x.lore.filter((o: any) => o !== it).map((o: any) => o.id)); })} />
            <Select label="Cách bật" value={e.activation || 'director'} options={[['constant', 'constant'], ['keyword', 'keyword'], ['director', 'director']]}
              onChange={v => edit(x => { x.lore[i].activation = v; })} />
          </div>
          {(e.activation || 'director') === 'keyword' && <ListField label="Từ khóa" sep="," value={e.keys} onChange={v => edit(x => { x.lore[i].keys = v; })} />}
          {(e.activation || 'director') === 'director' && <Text label="Khi nào dùng" value={e.when} onChange={v => edit(x => { x.lore[i].when = v; })} />}
          <Area label="Nội dung" value={e.content} onChange={v => edit(x => { x.lore[i].content = v; })} />
        </Card>
      ))}
      <AddButton label="Thêm mục lore" onClick={() => edit(x => { x.lore.push({ id: uniq('lore', x.lore.map((o: any) => o.id)), title: '', activation: 'keyword', keys: [], when: '', content: '' }); })} />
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
        <Select label="Chế độ" value={w.clock.mode} options={[['calendar', 'Lịch'], ['day_counter', 'Đếm ngày'], ['timeless', 'Không thời gian']]}
          onChange={v => edit(x => { x.clock.mode = v; })} />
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
        <Select label="Kênh" value={op.channel_type} options={[['in_person', 'Gặp trực tiếp'], ['dm_text', 'Nhắn riêng'], ['group_text', 'Nhắn nhóm']]}
          onChange={v => edit(x => { x.opening.channel_type = v; })} />
      </div>
      <h3>Sự kiện có sẵn trước lượt 1</h3>
      <p className="muted">Ghi vào trí nhớ của những người trong "Ai biết" (all = mọi người).</p>
      {w.initial_facts.map((f: any, i: number) => (
        <Card key={f.id || i} onDelete={() => edit(x => { x.initial_facts.splice(i, 1); })} title={`Sự kiện ${i + 1}`}>
          <Area label="Nội dung" rows={2} value={f.text} onChange={v => edit(x => { x.initial_facts[i].text = v; })} />
          <div className="ed-grid">
            <ListField label="Ai biết (id)" sep="," value={f.known_by} onChange={v => edit(x => { x.initial_facts[i].known_by = v; })} />
            <ListField label="Từ khóa" sep="," value={f.keywords} onChange={v => edit(x => { x.initial_facts[i].keywords = v; })} />
          </div>
        </Card>
      ))}
      <AddButton label="Thêm sự kiện" onClick={() => edit(x => {
        x.initial_facts.push({ id: uniq('fact_init', x.initial_facts.map((o: any) => o.id)), time: 'trước mở đầu', text: '', entities: ['user'], known_by: ['all'], keywords: [], status: 'active' });
      })} />
    </>
  );
}

function CharList({ w, edit, onOpen, onImport }: { w: World; edit: Edit; onOpen: (i: number) => void; onImport: () => void }) {
  const [name, setName] = useState('');
  const bad = issues(w);
  const create = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    let idx = 0;
    edit(x => { idx = addChar(x, name); });
    setName('');
    onOpen(idx);
  };
  return (
    <>
      <ul className="ed-chars">
        {w.cast.map((c: any, i: number) => {
          const ch = w.characters[c.char_id];
          const n = ch?.meta?.name || c.char_id;
          const errs = bad.filter(b => b.at === `char:${i}` && b.level === 'err').length;
          return (
            <li key={c.char_id}>
              <button type="button" onClick={() => onOpen(i)}>
                {ch?.meta?.avatar
                  ? <img className="avatar" src={ch.meta.avatar} alt="" style={{ width: 36, height: 36 }} />
                  : <span className="avatar avatar-text" style={{ width: 36, height: 36, ['--hue' as any]: hueOf(c.char_id) }}>{initials(n)}</span>}
                <span className="ed-char-text"><strong>{n}</strong><span className="muted">{ch?.core?.one_liner || c.role_in_world || 'Chưa có mô tả'}</span></span>
                {errs > 0 && <span className="ed-badge" title={`${errs} lỗi`}>{errs}</span>}
                <IconChevron size={16} />
              </button>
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

function CharDetail({ w, edit, i, onBack }: { w: World; edit: Edit; i: number; onBack: () => void }) {
  const entry = w.cast[i];
  if (!entry) return null;
  const id = entry.char_id;
  const c = w.characters[id];
  const setC = (fn: (ch: any) => void) => edit(x => fn(x.characters[x.cast[i].char_id]));
  const setE = (fn: (en: any) => void) => edit(x => fn(x.cast[i]));
  return (
    <div key={id}>
      <div className="ed-detail-head">
        <button type="button" className="ed-link" onClick={onBack}><IconChevron size={15} /> Tất cả nhân vật</button>
        <div className="row-actions">
          <button type="button" onClick={() => download(c, `${id}.char-v2.json`)}><IconDownload size={16} /> Tải card</button>
          <button type="button" className="danger" onClick={() => { if (confirm(`Xóa ${c.meta.name || id}?`)) { edit(x => deleteChar(x, i)); onBack(); } }}><IconTrash size={16} /> Xóa</button>
        </div>
      </div>
      <AvatarPicker id={id} name={c.meta.name} url={c.meta.avatar} onChange={u => setC(ch => { if (u) ch.meta.avatar = u; else delete ch.meta.avatar; })} />
      <div className="ed-grid">
        <Text label="Tên đầy đủ" value={c.meta.name} onChange={v => setC(ch => { ch.meta.name = v; })} />
        <IdField label="id" value={id} onCommit={v => edit(x => renameChar(x, i, v))} />
        <Text label="Tuổi" type="number" value={c.meta.age} onChange={v => setC(ch => { ch.meta.age = v === '' ? '' : +v; })} />
        <Text label="Giới tính" value={c.meta.gender} onChange={v => setC(ch => { ch.meta.gender = v; })} />
      </div>
      <ListField label="Tên gọi khác" sep="," hint="Cách các nhân vật khác gọi người này, ví dụ: Kim Ngân, bé Ngân." value={c.meta.aliases} onChange={v => setC(ch => { ch.meta.aliases = v; })} />
      <Check label="Nhân vật hư cấu (bắt buộc)" value={c.meta.fictional === true} onChange={v => setC(ch => { ch.meta.fictional = v; })} />

      <h3>Cốt lõi</h3>
      <Text label="Mô tả một dòng" max={140} value={c.core.one_liner} onChange={v => setC(ch => { ch.core.one_liner = v; })} />
      <ListField label="Tính cách" hint="Mỗi dòng một nét." value={c.core.personality} onChange={v => setC(ch => { ch.core.personality = v; })} />
      <Area label="Giá trị sống" rows={2} value={c.core.values} onChange={v => setC(ch => { ch.core.values = v; })} />
      <ListField label="Giới hạn cứng" value={c.core.boundaries} onChange={v => setC(ch => { ch.core.boundaries = v; })} />

      <h3>Giọng nói</h3>
      <div className="ed-grid">
        <Text label="Phương ngữ" value={c.voice.dialect} onChange={v => setC(ch => { ch.voice.dialect = v; })} />
        <Text label="Nhịp nói, sắc thái" value={c.voice.tone} onChange={v => setC(ch => { ch.voice.tone = v; })} />
      </div>
      <Text label="Khi nói trực tiếp" value={c.voice.modes.in_person.style} onChange={v => setC(ch => { ch.voice.modes.in_person.style = v; })} />
      <ListField label="Câu cửa miệng" value={c.voice.modes.in_person.tics} onChange={v => setC(ch => { ch.voice.modes.in_person.tics = v; })} />
      <ListField label="Câu mẫu khi nói" value={c.voice.modes.in_person.samples} onChange={v => setC(ch => { ch.voice.modes.in_person.samples = v; })} />
      <Text label="Khi nhắn tin" value={c.voice.modes.texting.style} onChange={v => setC(ch => { ch.voice.modes.texting.style = v; })} />
      <ListField label="Câu mẫu khi nhắn" value={c.voice.modes.texting.samples} onChange={v => setC(ch => { ch.voice.modes.texting.samples = v; })} />

      <h3>Ngoại hình và module</h3>
      <Area label="Ngoại hình" rows={2} value={c.appearance.summary} onChange={v => setC(ch => { ch.appearance.summary = v; })} />
      {c.modules.map((m: any, j: number) => (
        <Card key={m.id || j} title={`Module ${j + 1}`} onDelete={() => setC(ch => { ch.modules.splice(j, 1); })}>
          <div className="ed-grid">
            <Select label="Loại" value={m.type} options={[['backstory', 'Quá khứ'], ['habit', 'Thói quen'], ['skill', 'Kỹ năng'], ['secret', 'Bí mật']]}
              onChange={v => setC(ch => { ch.modules[j].type = v; })} />
            <Select label="Cách bật" value={m.activation} options={[['keyword', 'Theo từ khóa'], ['director_critical', 'Đạo diễn chọn']]}
              onChange={v => setC(ch => { ch.modules[j].activation = v; })} />
          </div>
          {m.activation === 'director_critical'
            ? <Text label="Khi nào dùng" value={m.when} onChange={v => setC(ch => { ch.modules[j].when = v; })} />
            : <ListField label="Từ khóa" sep="," value={m.keywords} onChange={v => setC(ch => { ch.modules[j].keywords = v; })} />}
          <Area label="Nội dung" rows={2} value={m.content} onChange={v => setC(ch => { ch.modules[j].content = v; })} />
        </Card>
      ))}
      <AddButton label="Thêm module" onClick={() => setC(ch => { ch.modules.push({ id: uniq('mod', ch.modules.map((o: any) => o.id)), type: 'backstory', activation: 'keyword', when: '', keywords: [], content: '' }); })} />

      <h3>Vai trong thế giới này</h3>
      <div className="ed-grid">
        <Text label="Vai trò" value={entry.role_in_world} onChange={v => setE(en => { en.role_in_world = v; })} />
        <Select label="Bắt đầu ở" value={entry.start_location} options={locOptions(w, '(chọn)')} onChange={v => setE(en => { en.start_location = v; })} />
      </div>
      <Area label="Mục tiêu chủ động" rows={2} value={entry.goal} onChange={v => setE(en => { en.goal = v; })} />
      <div className="ed-grid ed-grid-4">
        {SCHEDULE_SLOTS.map(([slot, label]) => (
          <Select key={slot} label={label} value={entry.schedule_hint?.[slot] || ''} options={locOptions(w, '(ở yên)')}
            onChange={v => setE(en => {
              const sched = { ...(en.schedule_hint || {}) };
              if (v) sched[slot] = v; else delete sched[slot];
              if (Object.keys(sched).length) en.schedule_hint = sched; else delete en.schedule_hint;
            })} />
        ))}
      </div>
      <p className="muted">Lịch sinh hoạt: tới giờ đó nhân vật tự đi tới nơi đã chọn, kể cả khi đang ở cạnh người chơi.</p>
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
      <AddButton label="Thêm bí mật" onClick={() => setE(en => { en.secrets.push({ id: uniq(`sec_${en.char_id}`, en.secrets.map((o: any) => o.id)), text: '', known_by: [en.char_id], reveal_when: '', keywords: [] }); })} />
    </div>
  );
}

const OVERRIDES: [string, string][] = [['private', 'Riêng tư'], ['public_formal', 'Nơi đông người'], ['tense', 'Lúc căng thẳng']];

function Relations({ w, edit, options }: { w: World; edit: Edit; options: Record<string, unknown> }) {
  const ids: string[] = w.cast.map((c: any) => c.char_id);
  const [src, setSrc] = useState(ids[0] || '');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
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
    try {
      const r = await api.bootstrapRelations(w, options);
      const edges = (r.state as any)?.relationships?.edges;
      if (edges) edit(x => { x.relationships.edges = edges; });
      setMsg(`Đã sinh xong quan hệ${r.cost ? ` ($${r.cost.toFixed(4)})` : ''}.`);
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
        <button type="button" onClick={boot} disabled={busy}><IconSpark size={16} /> {busy ? 'Đang sinh…' : 'Sinh quan hệ bằng AI ngay'}</button>
      </div>
      {msg && <p className="muted">{msg}</p>}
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
                  <Text label={`${label}: xưng`} value={e?.overrides?.[k]?.self || ''} onChange={v => setEdge(t, x => {
                    const o = { ...(x.overrides?.[k] || {}), self: v };
                    x.overrides = { ...(x.overrides || {}) };
                    if (o.self || o.call) x.overrides[k] = o; else delete x.overrides[k];
                  })} />
                  <Text label={`${label}: gọi`} value={e?.overrides?.[k]?.call || ''} onChange={v => setEdge(t, x => {
                    const o = { ...(x.overrides?.[k] || {}), call: v };
                    x.overrides = { ...(x.overrides || {}) };
                    if (o.self || o.call) x.overrides[k] = o; else delete x.overrides[k];
                  })} />
                </div>
              ))}
            </details>
          </Card>
        );
      })}
    </>
  );
}

function Checks({ w, go }: { w: World; go: (at: string) => void }) {
  const [server, setServer] = useState<{ ok: boolean; lines: string[] } | null>(null);
  const list = issues(w);
  const check = async () => {
    try {
      const r = await api.loadWorld(w);
      setServer({ ok: true, lines: r.warnings || [] });
    } catch (e) {
      setServer({ ok: false, lines: [(e as Error).message] });
    }
  };
  return (
    <>
      {!list.length && <p className="ed-issue ok">Không có lỗi nào.</p>}
      {list.map((x, k) => (
        <button key={k} type="button" className={`ed-issue ${x.level}`} onClick={() => go(x.at)}>
          <IconAlert size={16} /> {x.text}
        </button>
      ))}
      <div className="row-actions"><button type="button" onClick={check}>Kiểm tra bằng máy chủ</button></div>
      {server && (
        <>
          <p className={`ed-issue ${server.ok ? 'ok' : 'err'}`}>{server.ok ? 'Máy chủ nạp được thế giới này.' : 'Máy chủ báo lỗi.'}</p>
          {server.lines.map((l, k) => <p key={k} className={`ed-issue ${server.ok ? 'warn' : 'err'}`}>{l}</p>)}
        </>
      )}
    </>
  );
}

// ---- the editor -------------------------------------------------------------------------------
export function WorldEditor({ options, onPlay }: { options: Record<string, unknown>; onPlay: (pack: Pack, title: string) => Promise<void> }) {
  const reduce = useReducedMotion();
  const wRef = useRef<World>(normalize(null));
  const [, setVer] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [section, setSection] = useState<Section>('general');
  const [charIdx, setCharIdx] = useState<number | null>(null);
  const [saved, setSaved] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [busy, setBusy] = useState(false);
  const [flash, setFlash] = useState('');
  const timer = useRef<number | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const w = wRef.current;

  const save = useCallback(async () => {
    timer.current = null;
    setSaved('saving');
    try {
      await api.saveEditor(wRef.current);
      setSaved('saved');
    } catch {
      setSaved('error');
    }
  }, []);

  const edit: Edit = useCallback(fn => {
    fn(wRef.current);
    setVer(v => v + 1);
    if (timer.current) clearTimeout(timer.current);
    timer.current = window.setTimeout(save, 600);
  }, [save]);

  const replace = (next: World) => edit(x => { Object.keys(x).forEach(k => delete x[k]); Object.assign(x, normalize(next)); });

  useEffect(() => {
    api.editorDraft().then(d => { if (d) wRef.current = normalize(d); }).catch(() => undefined).finally(() => { setLoaded(true); setVer(v => v + 1); });
    return () => { if (timer.current) { clearTimeout(timer.current); save(); } };
  }, [save]);

  const navRef = useRef<HTMLElement>(null);
  useEffect(() => {
    navRef.current?.querySelector('button.on')?.scrollIntoView({ block: 'nearest', inline: 'center', behavior: reduce ? 'auto' : 'smooth' });
  }, [section, reduce]);
  useEffect(() => {
    if (!flash) return;
    const t = window.setTimeout(() => setFlash(''), 5000);
    return () => clearTimeout(t);
  }, [flash]);

  const go = (at: string) => {
    if (at.startsWith('char:')) { setSection('chars'); setCharIdx(+at.slice(5)); return; }
    setCharIdx(null);
    setSection(at as Section);
  };

  const importFiles = async (files: FileList | null) => {
    for (const f of Array.from(files || [])) {
      const buf = await f.arrayBuffer();
      let obj: any = null;
      try { obj = JSON.parse(new TextDecoder().decode(buf).replace(/^﻿/, '')); } catch { /* not JSON: a PNG card */ }
      try {
        if (obj && ['world-v2', 'rplab-world-1', 'rplab-group-1'].includes(obj.format)) {
          const r = await api.loadWorld(obj);
          if (!confirm(`Mở thế giới "${(r.pack as any).meta?.name || f.name}"? Bản đang soạn sẽ bị thay.`)) continue;
          replace(r.pack as World);
          go('general');
          continue;
        }
        const r = await api.importCard(buf, wRef.current.cast.map((c: any) => c.char_id));
        const v2 = r.char;
        let avatarNote = '';
        if (!obj && /^image\//.test(f.type || 'image/png')) {
          try {
            const img = await loadImage(f);
            v2.meta = { ...(v2.meta || {}), avatar: await api.uploadAvatar(await renderAvatar(img, defaultCrop(img.naturalWidth, img.naturalHeight))) };
            avatarNote = ' Ảnh của card đã thành ảnh đại diện, có thể căn lại trong thẻ nhân vật.';
          } catch (ex) {
            avatarNote = ` Chưa lấy được ảnh card: ${(ex as Error).message}`;
          }
        }
        edit(x => {
          x.characters[v2.id] = v2;
          x.cast.push(blankCast(v2.id));
          if (r.mo_dau?.loi_dan && !String(x.opening.narration || '').trim()) x.opening.narration = r.mo_dau.loi_dan;
          if (r.mo_dau?.boi_canh) x.lore.push({ id: uniq(slug(`boi canh ${v2.id}`), x.lore.map((o: any) => o.id)), title: `Bối cảnh ${v2.meta?.name || v2.id}`, activation: 'director', keys: [], when: '', content: r.mo_dau.boi_canh });
          Object.assign(x, normalize(x));
        });
        setFlash(`Đã thêm ${v2.meta?.name || v2.id}.${avatarNote}`);
        go(`char:${wRef.current.cast.length - 1}`);
      } catch (e) {
        setFlash(`${f.name}: ${(e as Error).message}`);
      }
    }
    if (fileRef.current) fileRef.current.value = '';
  };

  const play = async () => {
    const errs = issues(w).filter(x => x.level === 'err');
    if (errs.length) { go('check'); setFlash('Còn lỗi, sửa trước khi chơi.'); return; }
    setBusy(true);
    try {
      const r = await api.loadWorld(w);
      if (timer.current) clearTimeout(timer.current);
      await save();
      await onPlay(r.pack, w.meta.name || 'Thế giới mới');
    } catch (e) {
      setFlash((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!loaded) return <div className="panel"><p className="muted">Đang mở bản soạn…</p></div>;
  const list = issues(w);
  const errCount = (s: Section) => list.filter(x => x.level === 'err' && (s === 'chars' ? x.at.startsWith('char:') || x.at === 'chars' : x.at === s)).length;
  const fade = reduce ? { initial: { opacity: 0 }, animate: { opacity: 1 } } : { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 } };

  return (
    <div className="panel editor">
      <div className="ed-top">
        <div>
          <h2>{w.meta.name || 'Thế giới mới'}</h2>
          <span className="muted ed-saved">{saved === 'saving' ? 'Đang lưu…' : saved === 'saved' ? 'Đã lưu bản soạn' : saved === 'error' ? 'Chưa lưu được' : 'Bản soạn của vault này'}</span>
        </div>
        <button type="button" className="primary ed-play" onClick={play} disabled={busy}><IconPlay size={16} /> {busy ? 'Đang tạo…' : 'Chơi ngay'}</button>
      </div>
      <div className="row-actions ed-tools">
        <button type="button" onClick={() => { if (confirm('Bắt đầu thế giới mới? Bản đang soạn sẽ bị thay.')) { replace(normalize(null)); go('general'); } }}><IconPlus size={16} /> Mới</button>
        <button type="button" onClick={() => fileRef.current?.click()}><IconUpload size={16} /> Mở file</button>
        <button type="button" onClick={async () => { if (confirm('Nạp mẫu ĐH Bến Nghé? Bản đang soạn sẽ bị thay.')) { replace(await api.sampleWorld('ben_nghe')); go('general'); } }}>Mẫu Bến Nghé</button>
        <button type="button" onClick={async () => { if (confirm('Nạp mẫu Hoa Phượng? Bản đang soạn sẽ bị thay.')) { replace(await api.sampleWorld('hoa_phuong')); go('general'); } }}>Mẫu Hoa Phượng</button>
        <button type="button" onClick={() => download(w, `${slug(w.meta.name)}.world-v2.json`)}><IconDownload size={16} /> Tải .json</button>
        <input ref={fileRef} type="file" accept=".json,.png" multiple hidden onChange={e => importFiles(e.target.files)} />
      </div>
      {flash && <p className="system-note ed-flash" role="status">{flash}</p>}
      <nav ref={navRef} className="ed-nav" aria-label="Mục soạn">
        {SECTIONS.map(([s, label]) => (
          <button key={s} type="button" className={section === s ? 'on' : ''} onClick={() => go(s)} aria-current={section === s}>
            {label}
            {s === 'chars' && <span className="ed-count">{w.cast.length}</span>}
            {s === 'places' && <span className="ed-count">{Object.keys(w.locations).length}</span>}
            {errCount(s) > 0 && <span className="ed-badge">{errCount(s)}</span>}
            {section === s && <motion.span layoutId="ed-pill" className="pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
          </button>
        ))}
      </nav>
      <AnimatePresence mode="wait" initial={false}>
        <motion.div key={`${section}-${charIdx ?? ''}`} {...fade} exit={{ opacity: 0 }} transition={{ duration: reduce ? 0.1 : 0.18 }}>
          {section === 'general' && <General w={w} edit={edit} />}
          {section === 'places' && <Places w={w} edit={edit} />}
          {section === 'chars' && (charIdx == null || !w.cast[charIdx]
            ? <CharList w={w} edit={edit} onOpen={setCharIdx} onImport={() => fileRef.current?.click()} />
            : <CharDetail w={w} edit={edit} i={charIdx} onBack={() => setCharIdx(null)} />)}
          {section === 'opening' && <Opening w={w} edit={edit} />}
          {section === 'lore' && <Lore w={w} edit={edit} />}
          {section === 'rel' && <Relations w={w} edit={edit} options={options} />}
          {section === 'check' && <Checks w={w} go={go} />}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
