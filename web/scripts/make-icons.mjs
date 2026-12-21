// Generates the PWA icons (original art: a white "spot" ring on the accent colour).
// Usage: node scripts/make-icons.mjs   -> writes public/icons/*.png (committed).
import { deflateSync } from "node:zlib";
import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const out = fileURLToPath(new URL("../public/icons/", import.meta.url));
const BG = [0xe8, 0x74, 0x3b]; // --accent
const FG = [0xff, 0xff, 0xff];

function crc32(buf) {
  let c, crc = ~0;
  for (const b of buf) {
    c = (crc ^ b) & 0xff;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crc = (crc >>> 8) ^ c;
  }
  return ~crc >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type), data]);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
}
function png(size, scale) {
  // scale = fraction of the canvas the artwork spans (maskable icons keep it inside the safe zone)
  const SS = 3; // supersampling for smooth edges
  const raw = Buffer.alloc(size * (size * 3 + 1));
  const c = size / 2, R = (size / 2) * scale;
  for (let y = 0; y < size; y++) {
    raw[y * (size * 3 + 1)] = 0;
    for (let x = 0; x < size; x++) {
      let fg = 0;
      for (let sy = 0; sy < SS; sy++) for (let sx = 0; sx < SS; sx++) {
        const d = Math.hypot(x + (sx + 0.5) / SS - c, y + (sy + 0.5) / SS - c) / R;
        if ((d <= 1 && d >= 0.72) || d <= 0.34) fg++; // outer ring + centre dot
      }
      const t = fg / (SS * SS);
      for (let i = 0; i < 3; i++)
        raw[y * (size * 3 + 1) + 1 + x * 3 + i] = Math.round(BG[i] + (FG[i] - BG[i]) * t);
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0); ihdr.writeUInt32BE(size, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0)),
  ]);
}

mkdirSync(out, { recursive: true });
const files = {
  "icon-192.png": png(192, 0.8),
  "icon-512.png": png(512, 0.8),
  "icon-maskable-512.png": png(512, 0.55), // full-bleed background, art inside the 80% safe zone
  "apple-touch-icon.png": png(180, 0.8),
};
for (const [name, buf] of Object.entries(files)) writeFileSync(out + name, buf);
console.log("wrote", Object.keys(files).join(", "));
