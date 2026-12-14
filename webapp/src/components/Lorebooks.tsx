import { useEffect, useRef, useState } from 'react';
import { api, type LoreBook } from '../api';
import { IconDownload, IconTrash, IconUpload } from './Icons';

const EXAMPLE = {
  format: 'rplab-lore-1',
  name: 'Lorebook mẫu',
  description: 'Xem docs/LORE_SCHEMA.md để biết đủ các trường.',
  entries: [
    {
      id: 'luat_truong',
      title: 'Nội quy trường',
      kind: 'rule',
      content: 'Sau 22h ký túc xá khóa cổng; ai về muộn phải ký sổ với bảo vệ.',
      activate: { on: 'always' },
    },
    {
      id: 'phong_302',
      title: 'Phòng 302',
      kind: 'place',
      content: 'Phòng góc tầng 3, cửa kính nhìn ra sân bóng, rèm xanh luôn kéo hờ.',
      activate: { on: 'mention', keys: ['phòng 302', '302'] },
      sticky: 2,
    },
    {
      id: 'bi_mat_thu',
      title: 'Lá thư chưa gửi',
      kind: 'fact',
      content: 'Có một lá thư viết tay kẹp trong cuốn giáo trình trên bàn.',
      activate: { on: 'mention', keys: ['lá thư', 'giáo trình'] },
      known_by: ['all'],
    },
  ],
};

function download(name: string, data: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type Report = { file: string; ok: boolean; lines: string[] };

export function Lorebooks() {
  const [books, setBooks] = useState<LoreBook[] | null>(null);
  const [reports, setReports] = useState<Report[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.lore4().then(setBooks).catch(e => setErr((e as Error).message));
  }, []);

  const importFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    setBusy(true);
    const out: Report[] = [];
    for (const f of Array.from(files)) {
      let obj: unknown;
      try {
        obj = JSON.parse(await f.text());
      } catch {
        out.push({ file: f.name, ok: false, lines: ['Không đọc được JSON.'] });
        continue;
      }
      try {
        const r = await api.lore4Import(obj);
        if (r.ok) {
          setBooks(r.books || []);
          out.push({ file: f.name, ok: true, lines: [`${r.replaced ? 'Đã thay' : 'Đã thêm'} “${r.book?.name}” (${r.book?.entries.length} mục).`, ...(r.warnings || [])] });
        } else {
          out.push({ file: f.name, ok: false, lines: [...(r.errors || []), ...(r.warnings || [])] });
        }
      } catch (e) {
        out.push({ file: f.name, ok: false, lines: [(e as Error).message] });
      }
    }
    setReports(out);
    setBusy(false);
    if (input.current) input.current.value = '';
  };

  const update = async (id: string, change: { enabled?: boolean; delete?: boolean }) => {
    try {
      setBooks(await api.lore4Update({ id, ...change }));
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <div className="lb">
      {books && books.length === 0 && <p className="muted">Chưa có lorebook nào.</p>}
      {books && books.length > 0 && (
        <ul className="lb-list">
          {books.map(b => (
            <li key={b.id} className={b.enabled ? '' : 'off'}>
              <label className="lb-name">
                <input type="checkbox" checked={b.enabled} onChange={e => update(b.id, { enabled: e.target.checked })} />
                <span><strong>{b.name}</strong><small className="muted"> · {b.entries.length} mục · {b.entries.filter(e => e.on === 'always').length} luôn bật</small></span>
              </label>
              <button type="button" className="icon-btn" title="Tải file" aria-label={`Tải ${b.name}`}
                onClick={async () => download(`${b.name}.rplab-lore.json`, await api.lore4Export(b.id))}><IconDownload size={16} /></button>
              <button type="button" className="icon-btn" title="Xóa" aria-label={`Xóa ${b.name}`}
                onClick={() => { if (confirm(`Xóa lorebook “${b.name}”?`)) update(b.id, { delete: true }); }}><IconTrash size={16} /></button>
            </li>
          ))}
        </ul>
      )}
      <div className="row-actions">
        <button type="button" className="primary" disabled={busy} onClick={() => input.current?.click()}>
          <IconUpload size={16} /> {busy ? 'Đang nhập…' : 'Nhập lorebook'}
        </button>
        <button type="button" onClick={() => download('lorebook-mau.rplab-lore.json', EXAMPLE)}><IconDownload size={16} /> File mẫu</button>
        <input ref={input} type="file" accept=".json,application/json" multiple hidden onChange={e => importFiles(e.target.files)} />
      </div>
      {reports.map(r => (
        <div key={r.file} className={`lb-report ${r.ok ? 'ok' : 'bad'}`}>
          <strong>{r.file}</strong>
          <ul>{r.lines.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </div>
      ))}
      {err && <p className="ms-err">{err}</p>}
    </div>
  );
}
