# SpotMe web

Next.js static export (Cloudflare Pages). API base URL: `NEXT_PUBLIC_API_URL` (see `.env.example`).

- Dev: `npm run dev` then open `/e/<any-slug>` (dev-only rewrite to the event shell)
- Test / lint: `npm test`, `npm run lint`
- Preview the export with the `/e/*` fallback: `npm run build && npm run serve:export` (port 3000, or `node scripts/serve-export.mjs 4000`)
- Production: `public/_redirects` sends every `/e/*` to the single prerendered shell `/e/_event`; the page reads the slug from the URL.
