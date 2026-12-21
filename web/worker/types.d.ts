// Minimal local declarations for the Cloudflare Workers runtime pieces the admin
// Worker uses. We deliberately do not depend on @cloudflare/workers-types (large
// dependency tree, lockfile risk); only what admin-worker.ts touches is declared.

/** A service-binding-like object; `env.ASSETS` (static assets binding) is one. */
export interface Fetcher {
  fetch(input: Request | string, init?: RequestInit): Promise<Response>;
}

export interface ExecutionContext {
  waitUntil(promise: Promise<unknown>): void;
  passThroughOnException(): void;
}

/** Bindings of the `spotme-admin` Worker (see wrangler.admin.jsonc). */
export interface Env {
  ASSETS: Fetcher;
  /** Cloud Run API origin, https only, e.g. https://spotme-api-....run.app */
  API_BASE: string;
  /** Worker secret (`wrangler secret put ADMIN_SECRET`), never in the repo. */
  ADMIN_SECRET: string;
  /** `<team>.cloudflareaccess.com` (Zero Trust team domain). */
  ACCESS_TEAM_DOMAIN: string;
  /** Application Audience (AUD) tag of the Access application. */
  ACCESS_AUD: string;
}

/** Cloudflare-specific fetch options (ignored outside the Workers runtime). */
export interface CfRequestInit extends RequestInit {
  cf?: { cacheTtl?: number; cacheEverything?: boolean };
}
