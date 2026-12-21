import QRCode from "qrcode";

const DARK = "#1f1e1d";
const LIGHT = "#ffffff";

/** Absolute guest URL of an event. */
export function eventUrl(slug: string, origin?: string): string {
  return `${origin ?? window.location.origin}/e/${encodeURIComponent(slug)}`;
}

/** SVG markup for a QR code (error correction M, quiet zone 4). */
export function qrSvg(url: string): Promise<string> {
  return QRCode.toString(url, {
    type: "svg",
    errorCorrectionLevel: "M",
    margin: 4,
    color: { dark: DARK, light: LIGHT },
  });
}

/** Rasterise SVG markup to a PNG on a white background. */
export async function qrPngBlob(svg: string, size = 1024): Promise<Blob> {
  // The qrcode SVG has only a viewBox; iOS Safari then reports a 0x0 intrinsic size. Force explicit dimensions.
  const sized = svg.replace(
    /<svg\b([^>]*)>/,
    (_m, attrs: string) => `<svg${attrs.replace(/\s(?:width|height)="[^"]*"/g, "")} width="${size}" height="${size}">`,
  );
  const svgUrl = URL.createObjectURL(new Blob([sized], { type: "image/svg+xml" }));
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("QR image failed to load"));
      el.src = svgUrl;
    });
    const canvas = document.createElement("canvas");
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Canvas unavailable");
    ctx.fillStyle = LIGHT;
    ctx.fillRect(0, 0, size, size);
    ctx.drawImage(img, 0, 0, size, size);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("PNG export failed"))), "image/png"),
    );
  } finally {
    URL.revokeObjectURL(svgUrl);
  }
}
