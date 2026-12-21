/**
 * Origin of the public GUEST site (used for QR codes and copied links).
 * The admin UI is served from a different host, so `window.location.origin` is only a fallback.
 * NEXT_PUBLIC_GUEST_ORIGIN is a public, build-time value; anything that is not https:// (or a
 * local http dev origin) is ignored.
 */
const OK = /^(https:\/\/[^\s/]+|http:\/\/(?:localhost|127\.0\.0\.1)(?::\d+)?)$/;

export function guestOrigin(): string {
  const raw = (process.env.NEXT_PUBLIC_GUEST_ORIGIN ?? "").trim().replace(/\/+$/, "");
  return OK.test(raw) ? raw : window.location.origin;
}
