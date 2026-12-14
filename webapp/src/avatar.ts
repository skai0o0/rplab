/** Avatars are cropped and shrunk in the browser, then uploaded as one small square image. */
export const AVATAR_SIZE = 256;

export type Crop = { x: number; y: number; size: number }; // source pixels

export function loadImage(src: Blob | string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = typeof src === 'string' ? src : URL.createObjectURL(src);
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error('Không đọc được ảnh.'));
    img.src = url;
  });
}

/** Square crop near the top of a portrait (where the face usually is), centred on a landscape. */
export function defaultCrop(w: number, h: number): Crop {
  const size = Math.min(w, h);
  return { x: (w - size) / 2, y: h > w ? (h - size) * 0.15 : (h - size) / 2, size };
}

function toBlob(canvas: HTMLCanvasElement, type: string, q: number): Promise<Blob | null> {
  return new Promise(resolve => canvas.toBlob(resolve, type, q));
}

/** Draw the crop at 256 px. WebP where the browser can encode it (older Safari falls back to JPEG). */
export async function renderAvatar(img: HTMLImageElement, crop: Crop): Promise<Blob> {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = AVATAR_SIZE;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Trình duyệt không vẽ được ảnh.');
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(img, crop.x, crop.y, crop.size, crop.size, 0, 0, AVATAR_SIZE, AVATAR_SIZE);
  const webp = await toBlob(canvas, 'image/webp', 0.86);
  if (webp && webp.type === 'image/webp') return webp;
  // JPEG has no transparency: put a white card behind transparent PNGs
  ctx.globalCompositeOperation = 'destination-over';
  ctx.fillStyle = '#fff';
  ctx.fillRect(0, 0, AVATAR_SIZE, AVATAR_SIZE);
  const jpg = await toBlob(canvas, 'image/jpeg', 0.88);
  if (!jpg) throw new Error('Không nén được ảnh.');
  return jpg;
}
