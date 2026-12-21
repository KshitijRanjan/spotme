export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
export const MAX_SIDE = 1280;
const QUALITY = 0.9;

/** Draw a decoded image/video frame to a canvas downscaled to MAX_SIDE and encode as JPEG. */
export function encodeJpeg(source: CanvasImageSource, width: number, height: number): Promise<Blob | null> {
  const scale = Math.min(1, MAX_SIDE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) return Promise.resolve(null);
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", QUALITY));
}

function isHeic(file: File) {
  return /^image\/hei[cf]$/i.test(file.type) || /\.hei[cf]$/i.test(file.name);
}

/**
 * Prepare an uploaded file: re-encode as a downscaled JPEG when the browser can
 * decode it; otherwise pass the original through only if it fits the 10 MB limit.
 * Returns null when the photo is too large to send.
 */
export async function prepareUpload(file: File): Promise<Blob | null> {
  const passThrough = () => (file.size <= MAX_UPLOAD_BYTES ? file : null);
  if (isHeic(file) || typeof createImageBitmap !== "function") return passThrough();
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
    try {
      const out = await encodeJpeg(bmp, bmp.width, bmp.height);
      return out && out.size <= MAX_UPLOAD_BYTES ? out : passThrough();
    } finally {
      bmp.close?.();
    }
  } catch {
    return passThrough();
  }
}
