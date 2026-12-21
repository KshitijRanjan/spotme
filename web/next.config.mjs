import { PHASE_DEVELOPMENT_SERVER } from "next/constants.js";

// Production = static export (Cloudflare Pages). The single event shell is /e/_event;
// Cloudflare serves it for every /e/* via public/_redirects. In `next dev` we mimic
// that with a rewrite (rewrites are not allowed in export mode, hence dev-only).
export default function config(phase) {
  const dev = phase === PHASE_DEVELOPMENT_SERVER;
  return {
    turbopack: { root: import.meta.dirname },
    ...(dev ? {} : { output: "export" }),
    images: { unoptimized: true },
    ...(dev
      ? { rewrites: async () => [{ source: "/e/:slug((?!_event$)[^/]+)", destination: "/e/_event" }] }
      : {}),
  };
}
