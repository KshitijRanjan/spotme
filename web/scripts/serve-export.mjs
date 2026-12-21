// Serve the static export (out/) the way Cloudflare Pages does with public/_redirects:
// any /e/* path that is not a real file gets the event page shell (/e/_event.html).
// Usage: npm run build && node scripts/serve-export.mjs [port]   (default 3000, or $PORT)
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../out", import.meta.url));
const port = Number(process.argv[2] ?? process.env.PORT ?? 3000);
const types = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".svg": "image/svg+xml", ".ico": "image/x-icon",
  ".txt": "text/plain", ".woff": "font/woff", ".woff2": "font/woff2", ".png": "image/png",
  ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".webmanifest": "application/manifest+json",
  ".map": "application/json",
};

async function isFile(p) {
  try { return (await stat(p)).isFile(); } catch { return false; }
}

async function resolve(pathname) {
  const rel = normalize(decodeURIComponent(pathname)).replace(/^([/\\])+/, "");
  const base = join(root, rel);
  if (base !== root && !base.startsWith(root + sep)) return null;
  for (const c of [base, `${base}.html`, join(base, "index.html")]) {
    if (extname(c) !== "" || c.endsWith(".html")) { if (await isFile(c)) return c; }
  }
  if (/^e\/[^/]+/.test(rel) && !rel.startsWith("e/_next")) return join(root, "e/_event.html");
  return null;
}

createServer(async (req, res) => {
  try {
    const { pathname } = new URL(req.url, "http://x");
    const file = await resolve(pathname);
    if (!file) {
      res.writeHead(404, { "content-type": "text/plain" }).end("Not found");
      return;
    }
    res.writeHead(200, { "content-type": types[extname(file)] ?? "application/octet-stream" });
    res.end(await readFile(file));
  } catch {
    res.writeHead(400).end("Bad request");
  }
}).listen(port, () => console.log(`Serving out/ on http://localhost:${port}  (/e/* -> /e/_event.html)`));
