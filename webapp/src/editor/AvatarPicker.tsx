import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { defaultCrop, loadImage, renderAvatar } from '../avatar';
import { IconClose, IconTrash, IconUpload } from '../components/Icons';
import { hueOf, initials } from '../world';

const BOX = 240; // crop preview, CSS px

/** Character avatar in the editor: pick a picture, frame it in a circle, upload it. */
export function AvatarPicker({ id, name, url, onChange }: { id: string; name: string; url?: string; onChange: (url: string | null) => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [err, setErr] = useState('');
  return (
    <div className="av-pick">
      <button type="button" className="av-pick-face" onClick={() => fileRef.current?.click()} aria-label="Chọn ảnh đại diện">
        {url ? <img src={url} alt="" /> : <span className="avatar-text" style={{ ['--hue' as string]: String(hueOf(id)) }}>{initials(name || id)}</span>}
      </button>
      <div className="av-pick-side">
        <strong>Ảnh đại diện</strong>
        <div className="row-actions">
          <button type="button" onClick={() => fileRef.current?.click()}><IconUpload size={16} /> {url ? 'Đổi ảnh' : 'Chọn ảnh'}</button>
          {url && <button type="button" className="danger" onClick={() => onChange(null)}><IconTrash size={16} /> Bỏ ảnh</button>}
        </div>
        {err && <p className="error-text">{err}</p>}
      </div>
      <input ref={fileRef} type="file" accept="image/*" hidden onChange={async e => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (!f) return;
        setErr('');
        try { setImg(await loadImage(f)); } catch (ex) { setErr((ex as Error).message); }
      }} />
      <CropSheet img={img} onClose={() => setImg(null)} onDone={u => { setImg(null); onChange(u); }} />
    </div>
  );
}

export function CropSheet({ img, onClose, onDone }: { img: HTMLImageElement | null; onClose: () => void; onDone: (url: string) => void }) {
  const reduce = useReducedMotion();
  const [zoom, setZoom] = useState(1);
  const [off, setOff] = useState({ x: 0, y: 0 });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const drag = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);
  const w = img?.naturalWidth || 1, h = img?.naturalHeight || 1;
  const scale = (BOX / Math.min(w, h)) * zoom;
  const clamp = (o: { x: number; y: number }, s = scale) => ({
    x: Math.min(0, Math.max(BOX - w * s, o.x)),
    y: Math.min(0, Math.max(BOX - h * s, o.y)),
  });

  useEffect(() => {
    if (!img) return;
    const c = defaultCrop(w, h);
    const s = BOX / Math.min(w, h);
    setZoom(1);
    setOff({ x: -c.x * s, y: -c.y * s });
    setErr('');
  }, [img, w, h]);

  const setZoomKeep = (z: number) => {
    // keep the centre of the circle where it is while zooming
    const s2 = (BOX / Math.min(w, h)) * z;
    const cx = (BOX / 2 - off.x) / scale, cy = (BOX / 2 - off.y) / scale;
    setZoom(z);
    setOff(clamp({ x: BOX / 2 - cx * s2, y: BOX / 2 - cy * s2 }, s2));
  };

  const save = async () => {
    if (!img) return;
    setBusy(true);
    setErr('');
    try {
      const blob = await renderAvatar(img, { x: -off.x / scale, y: -off.y / scale, size: BOX / scale });
      onDone(await api.uploadAvatar(blob));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AnimatePresence>
      {img && (
        <motion.div className="sheet-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
          <motion.div className="sheet av-crop" role="dialog" aria-label="Căn ảnh đại diện" onClick={e => e.stopPropagation()}
            initial={{ y: reduce ? 0 : 40, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: reduce ? 0 : 40, opacity: 0 }}
            transition={{ type: 'spring', stiffness: 420, damping: 36 }}>
            <div className="sheet-head">
              <strong>Căn ảnh đại diện</strong>
              <button type="button" className="icon-btn" onClick={onClose} aria-label="Đóng"><IconClose /></button>
            </div>
            <p className="muted">Kéo ảnh để đưa khuôn mặt vào vòng tròn, dùng thanh trượt để phóng to.</p>
            <div className="av-crop-box" style={{ width: BOX, height: BOX }}
              onPointerDown={e => { (e.target as Element).setPointerCapture?.(e.pointerId); drag.current = { x: e.clientX, y: e.clientY, ox: off.x, oy: off.y }; }}
              onPointerMove={e => { const d = drag.current; if (d) setOff(clamp({ x: d.ox + e.clientX - d.x, y: d.oy + e.clientY - d.y })); }}
              onPointerUp={() => { drag.current = null; }}
              onPointerCancel={() => { drag.current = null; }}>
              <img src={img.src} alt="" draggable={false} style={{ width: w * scale, height: h * scale, transform: `translate(${off.x}px, ${off.y}px)` }} />
              <span className="av-crop-ring" aria-hidden />
            </div>
            <label className="av-zoom">
              <span>Phóng to</span>
              <input type="range" min={1} max={4} step={0.01} value={zoom} onChange={e => setZoomKeep(+e.target.value)} aria-label="Phóng to" />
            </label>
            {err && <p className="error-text" role="alert">{err}</p>}
            <div className="row-actions">
              <button type="button" className="primary" onClick={save} disabled={busy}>{busy ? 'Đang lưu…' : 'Dùng ảnh này'}</button>
              <button type="button" onClick={onClose}>Huỷ</button>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
