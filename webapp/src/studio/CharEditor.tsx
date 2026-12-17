/* eslint-disable @typescript-eslint/no-explicit-any */
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { api, type VerifyIssue } from '../api';
import { IconPlus, IconTrash, IconWand } from '../components/Icons';
import { AvatarPicker } from '../editor/AvatarPicker';
import { Area, Check, ListField, Select, Text } from '../editor/fields';
import { slug, uniq, type World } from '../editor/model';

const DIALECT_PRESETS = ['Nam Bộ', 'Bắc Bộ', 'Trung Bộ', 'Trung tính'];
const PRONOUN_CONTEXTS: [string, string][] = [
  ['close_peer', 'Bạn thân / ngang hàng'],
  ['acquaintance', 'Mới quen'],
  ['elder_formal', 'Người lớn / trang trọng'],
  ['angry', 'Khi bực / căng thẳng'],
];

export type CharSection = 'profile' | 'core' | 'voice' | 'appearance' | 'modules' | 'single';
const CHAR_SECTIONS: [CharSection, string][] = [
  ['profile', 'Hồ sơ'],
  ['core', 'Cốt lõi'],
  ['voice', 'Giọng nói'],
  ['appearance', 'Ngoại hình'],
  ['modules', 'Module'],
  ['single', 'Mở đầu 1-1'],
];
const SECTION_FIELDS: Record<CharSection, string[]> = {
  profile: ['meta'],
  core: ['core'],
  voice: ['voice'],
  appearance: ['appearance'],
  modules: ['modules'],
  single: ['scenario', 'greetings'],
};

function InlineIssues({ list }: { list: VerifyIssue[] }) {
  if (!list.length) return null;
  return (
    <div className="st-inline-issues">
      {list.map((it, i) => (
        <p key={i} className={`ed-issue ${it.level}`}>
          <span>{it.message}</span>
        </p>
      ))}
    </div>
  );
}

export function CharEditor({
  c,
  onChange,
  issues = [],
  sectionFilter,
  standalone = true,
}: {
  c: World;
  onChange: (fn: (ch: World) => void) => void;
  issues?: VerifyIssue[];
  sectionFilter?: CharSection;
  standalone?: boolean;
}) {
  const [aiBusy, setAiBusy] = useState('');
  const [aiMsg, setAiMsg] = useState('');
  const [outfitKey, setOutfitKey] = useState('');
  const [sec, setSec] = useState<CharSection>('profile');
  const reduce = useReducedMotion();
  const navRef = useRef<HTMLElement>(null);

  const useTabs = standalone && !sectionFilter;
  useEffect(() => {
    if (!useTabs) return;
    navRef.current?.querySelector('button.on')?.scrollIntoView({ block: 'nearest', inline: 'center', behavior: reduce ? 'auto' : 'smooth' });
  }, [sec, useTabs, reduce]);

  const byField = (prefix: string) =>
    issues.filter(it => (it.field || '').startsWith(prefix));
  const errCount = (s: CharSection) =>
    issues.filter(it => it.level === 'err' && SECTION_FIELDS[s].some(p => (it.field || '').startsWith(p))).length;

  const genVoiceSamples = async () => {
    setAiBusy('voice');
    setAiMsg('');
    try {
      const r = await api.creatorAssist({
        action: 'voice_samples',
        kind: 'char',
        data: c,
        payload: { char_id: c.id, prefer_model: 'writer' },
      });
      const patch = (r.patch || {}) as Record<string, any>;
      onChange(ch => {
        ch.voice = ch.voice || {};
        ch.voice.modes = ch.voice.modes || {};
        ch.voice.modes.in_person = {
          ...(ch.voice.modes.in_person || {}),
          ...(patch.tics?.length ? { tics: patch.tics } : {}),
          ...(patch.in_person_samples?.length ? { samples: patch.in_person_samples } : {}),
        };
        ch.voice.modes.texting = {
          ...(ch.voice.modes.texting || {}),
          ...(patch.texting_samples?.length ? { samples: patch.texting_samples } : {}),
        };
      });
      setAiMsg(`Đã sinh câu mẫu mới${r.cost ? ` ($${Number(r.cost).toFixed(4)})` : ''}.`);
    } catch (e) {
      setAiMsg((e as Error).message);
    } finally {
      setAiBusy('');
    }
  };

  const condenseST = async () => {
    if (!confirm('Rút gọn hồ sơ dài thành card char-v2 chuẩn RP Lab? Các trường cốt lõi và module sẽ được cập nhật.')) return;
    setAiBusy('st');
    setAiMsg('');
    try {
      const r = await api.creatorAssist({
        action: 'convert_st_card',
        kind: 'char',
        data: c,
        payload: { prefer_model: 'logic' },
      });
      if (r.char && typeof r.char === 'object') {
        onChange(ch => {
          const prevAvatar = ch.meta?.avatar;
          Object.keys(ch).forEach(k => delete ch[k]);
          Object.assign(ch, r.char);
          if (prevAvatar && ch.meta) ch.meta.avatar = prevAvatar;
        });
        setAiMsg(`Đã chuẩn hóa card${r.cost ? ` ($${Number(r.cost).toFixed(4)})` : ''}.`);
      }
    } catch (e) {
      setAiMsg((e as Error).message);
    } finally {
      setAiBusy('');
    }
  };

  const outfits: Record<string, string> = c.appearance?.outfits || { default: '' };
  const activeSec = sectionFilter || (useTabs ? sec : undefined);
  const show = (s: CharSection) => !activeSec || activeSec === s;
  const fade = reduce ? { initial: { opacity: 0 }, animate: { opacity: 1 } } : { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 } };

  const body = (
    <>
      {show('profile') && (
        <section className="st-sec">
          <h3>Hồ sơ & Danh tính</h3>
          <AvatarPicker
            id={c.id || 'nv'}
            name={c.meta?.name || ''}
            url={c.meta?.avatar}
            onChange={u => onChange(ch => {
              ch.meta = ch.meta || {};
              if (u) ch.meta.avatar = u;
              else delete ch.meta.avatar;
            })}
          />
          <div className="ed-grid">
            <Text label="Tên đầy đủ" value={c.meta?.name} onChange={v => onChange(ch => {
              ch.meta = ch.meta || {};
              ch.meta.name = v;
              if (standalone && (!ch.id || ch.id === 'nv' || ch.id === slug(ch.meta.name))) ch.id = slug(v);
            })} />
            {standalone && (
              <Text
                label="ID nhân vật"
                hint="Chỉ a-z, 0-9, _"
                value={c.id}
                onChange={v => onChange(ch => { ch.id = v.toLowerCase().replace(/[^a-z0-9_]/g, '_'); })}
              />
            )}
            <Text label="Tuổi" type="number" value={c.meta?.age ?? ''} onChange={v => onChange(ch => {
              ch.meta = ch.meta || {};
              ch.meta.age = v === '' ? '' : +v;
            })} />
            <Text label="Giới tính" value={c.meta?.gender} onChange={v => onChange(ch => {
              ch.meta = ch.meta || {};
              ch.meta.gender = v;
            })} />
          </div>
          <ListField
            label="Tên gọi khác"
            sep=","
            hint="Cách người khác gọi, ví dụ: Lan, bà Lan, chị Lan."
            value={c.meta?.aliases}
            onChange={v => onChange(ch => { ch.meta = ch.meta || {}; ch.meta.aliases = v; })}
          />
          <Check
            label="Nhân vật hư cấu (bắt buộc)"
            value={c.meta?.fictional === true}
            onChange={v => onChange(ch => { ch.meta = ch.meta || {}; ch.meta.fictional = v; })}
          />
          <InlineIssues list={byField('meta')} />
        </section>
      )}

      {show('core') && (
        <section className="st-sec">
          <div className="st-sec-head">
            <h3>Cốt lõi</h3>
            {c.core?.character_sheet && (
              <button type="button" className="st-mini-btn" disabled={!!aiBusy} onClick={condenseST}>
                <IconWand size={14} /> {aiBusy === 'st' ? 'Đang rút gọn…' : 'AI rút gọn SillyTavern'}
              </button>
            )}
          </div>
          <Text
            label="Mô tả một dòng"
            max={140}
            value={c.core?.one_liner}
            onChange={v => onChange(ch => { ch.core = ch.core || {}; ch.core.one_liner = v; })}
          />
          <ListField
            label="Tính cách"
            hint="Mỗi dòng một nét hành vi cụ thể (viết ngôi thứ ba)."
            value={c.core?.personality}
            onChange={v => onChange(ch => { ch.core = ch.core || {}; ch.core.personality = v; })}
          />
          <Area
            label="Giá trị sống"
            rows={2}
            value={c.core?.values}
            onChange={v => onChange(ch => { ch.core = ch.core || {}; ch.core.values = v; })}
          />
          <ListField
            label="Giới hạn cứng"
            rows={2}
            value={c.core?.boundaries}
            onChange={v => onChange(ch => { ch.core = ch.core || {}; ch.core.boundaries = v; })}
          />
          {c.core?.character_sheet && (
            <details className="ed-more">
              <summary>Hồ sơ gốc nhập từ SillyTavern ({String(c.core.character_sheet).length} ký tự)</summary>
              <Area
                label="character_sheet"
                rows={4}
                value={c.core.character_sheet}
                onChange={v => onChange(ch => { ch.core.character_sheet = v; })}
              />
            </details>
          )}
          <InlineIssues list={byField('core')} />
        </section>
      )}

      {show('voice') && (
        <section className="st-sec">
          <div className="st-sec-head">
            <h3>Giọng nói & Xưng hô</h3>
            <button type="button" className="st-mini-btn" disabled={!!aiBusy} onClick={genVoiceSamples}>
              <IconWand size={14} /> {aiBusy === 'voice' ? 'Đang sinh…' : 'AI sinh 3 câu mẫu'}
            </button>
          </div>
          {aiMsg && <p className="muted st-note">{aiMsg}</p>}
          <div className="ed-grid">
            <label className="ed-field">
              <span>Phương ngữ</span>
              <input
                list="st-dialect-list"
                value={c.voice?.dialect ?? ''}
                onChange={e => onChange(ch => { ch.voice = ch.voice || {}; ch.voice.dialect = e.target.value; })}
              />
              <datalist id="st-dialect-list">
                {DIALECT_PRESETS.map(d => <option key={d} value={d} />)}
              </datalist>
            </label>
            <Text
              label="Nhịp nói, sắc thái"
              value={c.voice?.tone}
              onChange={v => onChange(ch => { ch.voice = ch.voice || {}; ch.voice.tone = v; })}
            />
          </div>
          <Text
            label="Khi nói trực tiếp (style)"
            value={c.voice?.modes?.in_person?.style}
            onChange={v => onChange(ch => {
              ch.voice = ch.voice || {};
              ch.voice.modes = ch.voice.modes || {};
              ch.voice.modes.in_person = { ...(ch.voice.modes.in_person || {}), style: v };
            })}
          />
          <ListField
            label="Câu cửa miệng (tics)"
            rows={2}
            hint="Tối đa 3 câu trọn vẹn, không kết bằng dấu ..."
            value={c.voice?.modes?.in_person?.tics}
            onChange={v => onChange(ch => { ch.voice.modes.in_person.tics = v; })}
          />
          <ListField
            label="Câu mẫu khi nói (3 tình huống)"
            rows={4}
            hint="Thường ngày / khi vui hoặc trêu / khi bực hoặc ngại. Tối đa 1 chỗ '...' cả bộ."
            value={c.voice?.modes?.in_person?.samples}
            onChange={v => onChange(ch => { ch.voice.modes.in_person.samples = v; })}
          />
          <Text
            label="Khi nhắn tin (style)"
            value={c.voice?.modes?.texting?.style}
            onChange={v => onChange(ch => { ch.voice.modes.texting.style = v; })}
          />
          <ListField
            label="Câu mẫu khi nhắn"
            rows={3}
            value={c.voice?.modes?.texting?.samples}
            onChange={v => onChange(ch => { ch.voice.modes.texting.samples = v; })}
          />
          <details className="ed-more">
            <summary>Xưng hô mặc định theo hoàn cảnh (pronoun_defaults)</summary>
            {PRONOUN_CONTEXTS.map(([ctxKey, label]) => {
              const pair = c.voice?.pronoun_defaults?.[ctxKey] || { self: '', call: '' };
              return (
                <div key={ctxKey} className="ed-grid">
                  <Text
                    label={`${label}: xưng`}
                    value={pair.self}
                    onChange={v => onChange(ch => {
                      ch.voice.pronoun_defaults = ch.voice.pronoun_defaults || {};
                      ch.voice.pronoun_defaults[ctxKey] = { ...pair, self: v };
                    })}
                  />
                  <Text
                    label={`${label}: gọi`}
                    value={pair.call}
                    onChange={v => onChange(ch => {
                      ch.voice.pronoun_defaults = ch.voice.pronoun_defaults || {};
                      ch.voice.pronoun_defaults[ctxKey] = { ...pair, call: v };
                    })}
                  />
                </div>
              );
            })}
          </details>
          <InlineIssues list={byField('voice')} />
        </section>
      )}

      {show('appearance') && (
        <section className="st-sec">
          <h3>Ngoại hình & Trang phục</h3>
          <Area
            label="Ngoại hình"
            rows={3}
            value={c.appearance?.summary}
            onChange={v => onChange(ch => { ch.appearance = ch.appearance || {}; ch.appearance.summary = v; })}
          />
          <div className="st-outfits">
            {Object.entries(outfits).map(([k, val]) => (
              <motion.div key={k} layout="position" className="ed-card" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ type: 'spring', stiffness: 420, damping: 34 }}>
                <div className="ed-card-head">
                  <strong>Trang phục: {k}</strong>
                  {k !== 'default' && (
                    <button
                      type="button"
                      className="icon-btn danger"
                      aria-label={`Xóa trang phục ${k}`}
                      onClick={() => onChange(ch => { delete ch.appearance.outfits[k]; })}
                    >
                      <IconTrash size={15} />
                    </button>
                  )}
                </div>
                <Area
                  label="Mô tả"
                  rows={2}
                  value={val}
                  onChange={v => onChange(ch => {
                    ch.appearance = ch.appearance || {};
                    ch.appearance.outfits = ch.appearance.outfits || {};
                    ch.appearance.outfits[k] = v;
                  })}
                />
              </motion.div>
            ))}
            <div className="ed-inline">
              <input
                value={outfitKey}
                onChange={e => setOutfitKey(e.target.value)}
                placeholder="Mã trang phục mới (vd: casual, uniform)"
                aria-label="Mã trang phục mới"
              />
              <button
                type="button"
                disabled={!outfitKey.trim()}
                onClick={() => {
                  const k = uniq(slug(outfitKey), Object.keys(outfits));
                  onChange(ch => {
                    ch.appearance = ch.appearance || {};
                    ch.appearance.outfits = { ...(ch.appearance.outfits || {}), [k]: '' };
                  });
                  setOutfitKey('');
                }}
              >
                <IconPlus size={15} /> Thêm đồ
              </button>
            </div>
          </div>
        </section>
      )}

      {show('modules') && (
        <section className="st-sec">
          <h3>Module nhân vật ({(c.modules || []).length}/3)</h3>
          <p className="muted">Chỉ dùng 0–3 module cho chi tiết cần bật đúng lúc. Mỗi module ≤ 300 ký tự.</p>
          {(c.modules || []).map((m: any, j: number) => (
            <motion.div key={m.id || j} layout="position" className="ed-card" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ type: 'spring', stiffness: 420, damping: 34 }}>
              <div className="ed-card-head">
                <strong>Module {j + 1} · {m.id}</strong>
                <button type="button" className="icon-btn danger" aria-label="Xóa module" onClick={() => onChange(ch => { ch.modules.splice(j, 1); })}>
                  <IconTrash size={16} />
                </button>
              </div>
              <div className="ed-grid">
                <Select
                  label="Loại"
                  value={m.type}
                  options={[['backstory', 'Quá khứ'], ['habit', 'Thói quen'], ['skill', 'Kỹ năng'], ['secret', 'Bí mật']]}
                  onChange={v => onChange(ch => { ch.modules[j].type = v; })}
                />
                <Select
                  label="Cách bật"
                  value={m.activation}
                  options={[['keyword', 'Theo từ khóa'], ['director_critical', 'Đạo diễn chọn']]}
                  onChange={v => onChange(ch => { ch.modules[j].activation = v; })}
                />
              </div>
              {m.activation === 'director_critical' ? (
                <Text label="Khi nào dùng" value={m.when} onChange={v => onChange(ch => { ch.modules[j].when = v; })} />
              ) : (
                <ListField label="Từ khóa" sep="," value={m.keywords} onChange={v => onChange(ch => { ch.modules[j].keywords = v; })} />
              )}
              <Area
                label={`Nội dung (${String(m.content || '').length}/300)`}
                rows={2}
                value={m.content}
                onChange={v => onChange(ch => { ch.modules[j].content = v; })}
              />
            </motion.div>
          ))}
          <button
            type="button"
            className="ed-add"
            onClick={() => onChange(ch => {
              ch.modules = ch.modules || [];
              ch.modules.push({
                id: uniq('mod', ch.modules.map((o: any) => o.id)),
                type: 'backstory',
                activation: 'keyword',
                when: '',
                keywords: [],
                content: '',
              });
            })}
          >
            <IconPlus size={16} /> Thêm module
          </button>
          <InlineIssues list={byField('modules')} />
        </section>
      )}

      {standalone && show('single') && (
        <section className="st-sec">
          <h3>Mở đầu cho Chat 1-1</h3>
          <p className="muted">Dùng khi tạo phiên chat đơn nhân vật (có thể tạo nhiều lời mở đầu để vuốt chọn ở lượt 0).</p>
          <Area
            label="Bối cảnh mặc định (scenario)"
            rows={2}
            value={c.scenario || ''}
            onChange={v => onChange(ch => { ch.scenario = v; })}
          />
          {(c.greetings || []).map((gr: string, idx: number) => (
            <motion.div key={idx} layout="position" className="ed-card" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ type: 'spring', stiffness: 420, damping: 34 }}>
              <div className="ed-card-head">
                <strong>Lời mở đầu #{idx + 1}</strong>
                <button
                  type="button"
                  className="icon-btn danger"
                  aria-label="Xóa lời mở đầu"
                  onClick={() => onChange(ch => { ch.greetings.splice(idx, 1); })}
                >
                  <IconTrash size={15} />
                </button>
              </div>
              <Area
                label="Nội dung (*hành động* và &quot;thoại&quot;)"
                rows={3}
                value={gr}
                onChange={v => onChange(ch => { ch.greetings[idx] = v; })}
              />
            </motion.div>
          ))}
          <button
            type="button"
            className="ed-add"
            onClick={() => onChange(ch => { ch.greetings = [...(ch.greetings || []), '']; })}
          >
            <IconPlus size={16} /> Thêm lời mở đầu 1-1
          </button>
        </section>
      )}
    </>
  );

  if (!useTabs) return <div className="st-char-form">{body}</div>;

  return (
    <div className="st-char-form">
      <nav ref={navRef} className="ed-nav" aria-label="Mục soạn nhân vật">
        {CHAR_SECTIONS.map(([s, label]) => (
          <button
            key={s}
            type="button"
            className={sec === s ? 'on' : ''}
            onClick={() => setSec(s)}
            aria-current={sec === s}
          >
            {label}
            {s === 'modules' && <span className="ed-count">{(c.modules || []).length}</span>}
            {errCount(s) > 0 && <span className="ed-badge">{errCount(s)}</span>}
            {sec === s && <motion.span layoutId="st-char-pill" className="pill" transition={{ type: 'spring', stiffness: 500, damping: 38 }} />}
          </button>
        ))}
      </nav>
      <AnimatePresence mode="wait" initial={false}>
        <motion.div key={sec} {...fade} exit={{ opacity: 0 }} transition={{ duration: reduce ? 0.1 : 0.18 }}>
          {body}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
